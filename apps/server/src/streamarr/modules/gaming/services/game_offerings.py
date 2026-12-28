"""The Games library owns the server's platform and store selection."""

from __future__ import annotations

from uuid import NAMESPACE_URL, uuid5

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.integrations.launchers.catalog import BY_KEY, runner_image
from streamarr.modules.gaming.models.container_profile import ContainerProfile
from streamarr.modules.gaming.services.game_platforms import (
    SUPPORTED_PLATFORMS,
    platform_folder,
    platform_label,
)
from streamarr.modules.settings.services.store import SettingsService

SETTING = "plugin.games.allowed_platforms"


def configured_platforms(values: list[str] | None) -> frozenset[str]:
    if not values:
        return SUPPORTED_PLATFORMS
    return (
        frozenset(
            slug
            for name in values
            if isinstance(name, str) and (slug := platform_folder(name))
        )
        & SUPPORTED_PLATFORMS
    )


def platform_allowed(permissions, platform: str | None) -> bool:
    """A missing session platform is never proof of a restricted player's right."""
    allowed = getattr(permissions, "game_platforms", None)
    return allowed is None or platform in allowed


async def offered_platforms(db: AsyncSession, permissions=None) -> frozenset[str]:
    choices = configured_platforms(await SettingsService(db).get(SETTING, []))
    allowed = getattr(permissions, "game_platforms", None)
    return choices if allowed is None else choices.intersection(allowed)


def platform_permissions(available: frozenset[str], sources) -> dict[str, str] | None:
    """A group or account can narrow, never expand, another platform selection."""
    for source in sources:
        rule = source.rules.get("games")
        if rule is not None and rule.platforms is not None:
            available = available.intersection(rule.platforms)
    if available == SUPPORTED_PLATFORMS:
        return None
    return {
        slug: platform_label(slug) for slug in sorted(available, key=platform_label)
    }


async def selection(db: AsyncSession, names: list[str]) -> dict:
    selected = {platform_folder(name): name for name in names if isinstance(name, str)}
    active = await db.scalars(
        select(ContainerProfile.launcher).where(
            ContainerProfile.launcher.in_(BY_KEY), ContainerProfile.enabled
        )
    )
    return {
        "allowed_launchers": sorted(active),
        "game_platforms": [
            {
                "slug": slug,
                "value": selected.get(slug, slug),
                "label": platform_label(slug),
            }
            for slug in sorted(SUPPORTED_PLATFORMS, key=platform_label)
        ],
    }


def _builtin(kind: str) -> ContainerProfile:
    # The migration seeds both runners. The same IDs work on a fresh
    # metadata-only database (and when enabling a new runner in the future).
    return ContainerProfile(
        guid=uuid5(NAMESPACE_URL, f"streamarr:runner:{kind}"),
        name=kind,
        kind=kind,
        is_builtin=True,
        runtime_profile="gow-app",
        docker_image=runner_image(kind),
        state_scope="game",
        env={},
    )


def _name(key: str, names: set[str]) -> str:
    name = key
    while name in names:
        name = f"runner-{name}"
    names.add(name)
    return name


async def _select_launchers(db: AsyncSession, keys: list[str]) -> None:
    if set(keys) - BY_KEY.keys():
        raise HTTPException(422, "Unknown launcher")
    profiles = (await db.scalars(select(ContainerProfile))).all()
    named = {profile.name for profile in profiles}
    catalog = {profile.launcher: profile for profile in profiles if profile.launcher}
    runners = {
        profile.kind: profile
        for profile in profiles
        if profile.is_builtin
        and not profile.launcher
        and profile.kind in {"linux", "wine"}
    }
    for key, profile in catalog.items():
        profile.enabled = key in keys
    for key in sorted(set(keys) - catalog.keys()):
        store = BY_KEY[key]
        runner = runners.get(store.runner)
        if runner is None:
            runner = _builtin(store.runner)
            runner.name = _name(store.runner, named)
            runners[store.runner] = runner
            db.add(runner)
        db.add(
            ContainerProfile(
                name=_name(key, named),
                kind="launcher",
                launcher=key,
                runner=runner,
                state_scope="user",
                runtime_profile="gow-app",
                env=store.preset()["env"],
            )
        )
    try:
        # Keep image bindings and the rest of the library update atomic.
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(409, "Game offerings changed. Reload and retry.") from exc


async def configure(db: AsyncSession, library: str, fields: dict) -> None:
    launchers = fields.pop("allowed_launchers", None)
    platforms = fields.get("allowed_platforms")
    if library != "games":
        if launchers is not None or platforms is not None:
            raise HTTPException(
                422, "Only the Games library can offer launchers and platforms"
            )
        return
    if platforms is not None:
        if any(platform_folder(name) not in SUPPORTED_PLATFORMS for name in platforms):
            raise HTTPException(422, "Unknown game platform")
        fields["allowed_platforms"] = list(dict.fromkeys(platforms))
    if launchers is not None:
        await _select_launchers(db, launchers)
