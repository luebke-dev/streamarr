"""Prepare immutable runner software before reserving a game or GPU slot."""

from __future__ import annotations

import asyncio
from functools import partial

from fastapi import HTTPException
from fastapi.responses import JSONResponse

from streamarr.integrations.launchers import proton, wine
from streamarr.integrations.launchers.catalog import BY_KEY, XBOX_PROFILES
from streamarr.integrations.launchers.install import SetupError
from streamarr.integrations.launchers.recipes import INSTALLERS
from streamarr.integrations.runner_packages.archives import (
    PROGRAMS,
    PROTON_PACKAGES,
)
from streamarr.integrations.runner_packages.bundled import BUNDLED
from streamarr.integrations.runner_packages.cache import Package, acquire, package_key
from streamarr.integrations.runner_packages.cores import Core

from .game_platforms import retro_core_for
from .runner_catalog import image_runner, runner_manifest

_CORES = frozenset(runner_manifest("retro")["cores"].values())
_WAIT_SECONDS = 3
_pending: dict[str, asyncio.Task[str]] = {}


class Preparing(Exception):
    """No session or reservation was created. Only this response is safe to retry."""

    @staticmethod
    def response() -> JSONResponse:
        return JSONResponse(
            {"status": "preparing_runner"},
            status_code=202,
            headers={"Cache-Control": "no-store", "Retry-After": "7"},
        )


def _forget(key: str, task: asyncio.Task[str]) -> None:
    if _pending.get(key) is task:
        del _pending[key]


def _finished(key: str, task: asyncio.Task[str]) -> None:
    if task.cancelled():
        _forget(key, task)
        return
    # A player may have closed the page during the download.
    task.exception()
    if _pending.get(key) is task:
        task.get_loop().call_later(30, _forget, key, task)


def _preparing(spec: Package) -> asyncio.Task[str]:
    key = package_key(spec)
    task = _pending.get(key)
    # Only the on-disk cache is shared across event loops. A task left
    # by a timed-out request belongs to the loop that created it.
    if (
        task is None
        or task.cancelled()
        or task.get_loop() is not asyncio.get_running_loop()
    ):
        task = asyncio.create_task(asyncio.to_thread(acquire, spec))
        _pending[key] = task
        task.add_done_callback(partial(_finished, key))
    return task


def proton_packages(build: proton.Build, *, steam: bool = False) -> dict[str, Package]:
    """The same content keys identify an installation, its test and subsequent play."""
    tool, runtime = PROTON_PACKAGES[build]
    result: dict[str, Package] = {"STREAMARR_PROTON_PACKAGE": tool}
    if not steam:
        result["STREAMARR_RUNTIME_PACKAGE"] = runtime
    return result


def wine_packages(version: str) -> dict[str, Package]:
    # Wine and standalone GE-Proton are mutually exclusive. A launcher
    # installer still has its own independent read-only mount.
    spec = wine.selected(version)
    return {"STREAMARR_RUNTIME_PACKAGE": spec} if spec else {}


async def stage_packages(specs: dict[str, Package]) -> None:
    """Wait for pinned software in a worker, without occupying a player or API request."""
    tasks = {package_key(spec): _preparing(spec) for spec in specs.values()}
    try:
        for key, task in tasks.items():
            if await asyncio.shield(task) != key:
                raise SetupError("Runner package verification failed.")
    finally:
        # Keep work still shared by other callers alive on cancellation.
        # A new attempt must verify completed packages again on disk.
        for key, task in tasks.items():
            if task.done():
                _forget(key, task)


def required(
    runner: str | None, platform: str | None, env: dict[str, str]
) -> dict[str, Package]:
    packages: dict[str, Package] = {}
    if (
        runner == "retro"
        and not env.get("RETRO_CORE")
        and (core := retro_core_for(platform))
    ):
        env["RETRO_CORE"] = core
    if launcher := env.get("STREAMARR_LAUNCHER"):
        if launcher not in INSTALLERS:
            raise HTTPException(422, "Unknown launcher.")
        packages["STREAMARR_RUNNER_PACKAGE"] = INSTALLERS[launcher]
    elif runner == "retro" and (core := env.get("RETRO_CORE")):
        if core not in _CORES:
            raise HTTPException(
                422, "Select a supported RetroArch core or a custom runner."
            )
        if core not in BUNDLED:
            packages["STREAMARR_RUNNER_PACKAGE"] = Core(core)
    elif runner in PROGRAMS:
        if runner == "xvalkyrie":
            if platform not in XBOX_PROFILES:
                raise HTTPException(422, "Select the Xbox console for this game.")
            env["STREAMARR_CONSOLE"] = platform
        packages["STREAMARR_RUNNER_PACKAGE"] = PROGRAMS[runner]
    packages.update(_pc_packages(runner, launcher, env))
    return packages


def _pc_packages(
    runner: str | None, launcher: str | None, env: dict[str, str]
) -> dict[str, Package]:
    if "STREAMARR_WINE_VERSION" in env:
        if runner != "wine" or (launcher and BY_KEY[launcher].runner != "wine"):
            raise HTTPException(422, "A Wine version requires the Wine runner.")
        if env.get("STREAMARR_GE_PROTON") == "1":
            raise HTTPException(422, "Select either Wine or GE-Proton.")
        try:
            return wine_packages(env["STREAMARR_WINE_VERSION"])
        except SetupError as exc:
            raise HTTPException(422, str(exc)) from exc
    if env.get("STREAMARR_GE_PROTON") == "1":
        if runner != "linux" or launcher not in (None, "steam"):
            raise HTTPException(422, "GE-Proton requires Steam or the Linux runner.")
        try:
            build = proton.selected(env)
        except SetupError as exc:
            raise HTTPException(422, str(exc)) from exc
        env["STREAMARR_PROTON_VERSION"] = build.version
        if not launcher and not env.get("GAME_EXE", "").lower().endswith(".exe"):
            raise HTTPException(422, "Select a Windows executable for GE-Proton.")
        return proton_packages(build, steam=bool(launcher))
    return {}


async def prepare(config: dict, env: dict[str, str] | None) -> dict[str, str] | None:
    """The API supplies content IDs only. Neither paths nor URLs come from players."""
    resolved = dict(env or {})
    runner = image_runner(config.get("docker_image"))
    platform = config.get("platform")
    if not platform and config.get("profile_name") in XBOX_PROFILES:
        platform = config["profile_name"]
    specs = required(runner, platform, resolved)
    if resolved.get("STREAMARR_WINE_VERSION") == wine.BUNDLED:
        # This value only cancels an inherited pin. The image default needs
        # neither a runtime mount nor support for optional Wine packages.
        del resolved["STREAMARR_WINE_VERSION"]
    if (
        runner == "linux"
        and "STREAMARR_RUNTIME_PACKAGE" in specs
        and config.get("state_scope") == "user"
    ):
        raise HTTPException(422, "Standalone GE-Proton needs a per-game profile.")
    if runner == "wine" and "STREAMARR_RUNTIME_PACKAGE" in resolved:
        spec = specs.get("STREAMARR_RUNTIME_PACKAGE")
        if not spec or resolved["STREAMARR_RUNTIME_PACKAGE"] != package_key(spec):
            raise HTTPException(422, "The selected Wine package has changed.")
    if not specs:
        return resolved if env is not None or resolved else None
    tasks = {slot: _preparing(spec) for slot, spec in specs.items()}
    # A slow download outlives the request, without occupying a database
    # connection or a stream slot. A retry rechecks all current permissions.
    _, pending = await asyncio.wait(tasks.values(), timeout=_WAIT_SECONDS)
    for slot, task in tasks.items():
        if task.done():
            try:
                key = task.result()
                if key != package_key(specs[slot]):
                    raise SetupError("Runner package verification failed.")
                resolved[slot] = key
            except SetupError as exc:
                raise HTTPException(503, str(exc)) from exc
            except OSError as exc:
                raise HTTPException(
                    503, "Runner storage unavailable. Check free space and permissions."
                ) from exc
            finally:
                if not pending or task.cancelled() or task.exception() is not None:
                    _forget(package_key(specs[slot]), task)
    if pending:
        raise Preparing
    return resolved
