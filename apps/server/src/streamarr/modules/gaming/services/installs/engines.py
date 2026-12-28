"""Resolve immutable PC runners and opt-in per-title GE-Proton for the installation worker."""

from __future__ import annotations

from streamarr.integrations.launchers import proton
from streamarr.integrations.launchers.install import SetupError
from streamarr.modules.computing.services import runners
from streamarr.modules.gaming.services import container_profiles as cp
from streamarr.modules.gaming.services import runner_packages
from streamarr.modules.gaming.services.game_offerings import offered_platforms
from streamarr.modules.gaming.services.runner_catalog import image_runner

from .storage import InstallError


def profile_key(key: str) -> str:
    return "linux" if key == "proton" else key


async def runtime(db, key: str, expected: str | None = None) -> str:
    key = profile_key(key)
    if key not in {"linux", "wine"} or "pc" not in await offered_platforms(db):
        raise InstallError("platform_disabled")
    profile = await cp.platform_runner(db, key)
    if (
        not profile
        or not profile.is_builtin
        or not profile.available
        or profile.launcher
        or profile.runtime_profile != "gow-app"
        or profile.kind != key
        or profile.state_scope != "game"
        or (profile.platforms and "pc" not in profile.platforms)
    ):
        raise InstallError("runner_unavailable")
    image = cp.effective_image(profile)
    if image_runner(image) != key or not cp.valid_image_reference(image):
        raise InstallError("runner_unavailable")
    if expected and image != expected:
        raise InstallError("runner_changed")
    return image


async def choices(db, nodes) -> list[dict]:
    result: list[dict] = []
    for key in ("wine", "linux", "proton"):
        hosts = [node.id for node in nodes if compatible(node, key)]
        if not hosts:
            continue
        try:
            image = await runtime(db, key)
        except InstallError:
            continue
        row: dict = {"id": key, "image": image, "hosts": hosts}
        if key == "proton":
            row.update(
                versions=list(proton.BUILDS), default_version=proton.DEFAULT.version
            )
        result.append(row)
    return result


def compatible(node, runner: str) -> bool:
    return bool(
        "gaming" in node.policy.roles
        and node.secret
        and (runner != "proton" or node.policy.proton_apparmor)
    )


async def validate_host(db, host: str, runner: str) -> None:
    node = await runners.by_id(host, db)
    if not compatible(node, runner):
        raise InstallError(
            "proton_disabled" if runner == "proton" else "host_unavailable"
        )


def packages(version: str | None):
    build = proton.BUILDS.get(version or "")
    if not build:
        raise InstallError("runner_changed")
    return runner_packages.proton_packages(build)


def pins(version: str | None) -> dict[str, str]:
    if version is None:
        return {}
    return {
        key: runner_packages.package_key(spec)
        for key, spec in packages(version).items()
    }


def environment(plan: dict) -> dict[str, str]:
    """Never silently substitute a newer tool, image or Steam runtime during review."""
    if plan["runner"] != "proton":
        if plan.get("proton_version") or plan.get("packages"):
            raise InstallError("runner_changed")
        return {}
    version = plan.get("proton_version")
    if not version or pins(version) != plan.get("packages"):
        raise InstallError("runner_changed")
    return {
        "STREAMARR_GE_PROTON": "1",
        "STREAMARR_PROTON_VERSION": version,
        **plan["packages"],
    }


async def prepare(plan: dict) -> None:
    if environment(plan):
        try:
            await runner_packages.stage_packages(packages(plan["proton_version"]))
        except (SetupError, OSError) as exc:
            raise InstallError("package_unavailable") from exc


async def check(db, job) -> str:
    plan = job.plan
    image = await runtime(db, plan["runner"], plan["image"])
    await validate_host(db, job.host, plan["runner"])
    environment(plan)
    return image
