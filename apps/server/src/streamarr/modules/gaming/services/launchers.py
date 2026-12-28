"""Store front ends are opt-in views of game profiles, never catalog entries."""

import asyncio
import os
from pathlib import Path
from uuid import UUID, uuid5

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.integrations.launchers.catalog import BY_GUID, DIRECT_STORES, Launcher
from streamarr.integrations.launchers.catalog import BY_KEY as BY_KEY
from streamarr.integrations.launchers.catalog import LAUNCHERS as LAUNCHERS
from streamarr.integrations.launchers.inventory import Installation, read_report
from streamarr.modules.gaming.models.container_profile import ContainerProfile
from streamarr.modules.gaming.services.game_offerings import offered_platforms
from streamarr.modules.media.models.media import (
    AvailabilityStatus,
    MediaItem,
    MediaType,
)
from streamarr.modules.users.models.user import User
from streamarr.modules.users.schemas.group import EffectivePermissions

_BY_PREFIX = {launcher.guid.bytes[:4]: launcher for launcher in LAUNCHERS}


def identify(guid: UUID | str | None) -> Launcher | None:
    if not guid:
        return None
    try:
        target = guid if isinstance(guid, UUID) else UUID(guid)
        if target.version == 8:
            return _BY_PREFIX.get(target.bytes[:4])
        return BY_GUID.get(target)
    except (ValueError, TypeError, AttributeError):
        return None


async def permitted(
    db: AsyncSession, user: User, permissions: EffectivePermissions
) -> bool:
    from streamarr.modules.libraries.services.library import LibraryService

    # PermissionService applies the age, streaming and library limits. Also
    # require the actual Games library to exist and be enabled on this server.
    return bool(
        permissions
        and permissions.user_id == user.guid
        and permissions.game_launchers_enabled
        and "pc" in await offered_platforms(db, permissions)
        and await LibraryService(db).get_library_by_type(MediaType.GAMES.value)
    )


def binding_id(profile: ContainerProfile, launcher: Launcher) -> UUID:
    # A renamed profile, a new binding or a scope change may mount another home.
    return uuid5(
        launcher.guid,
        f"{profile.guid}:{profile.name}:{profile.state_scope}:{profile.runner_guid}",
    )


def has_inventory(profile: ContainerProfile, launcher: Launcher) -> bool:
    """Trust the server's runner binding. An image name is not a capability."""
    return bool(
        profile.launcher == launcher.key
        and profile.available
        and profile.runner_guid
        and profile.runner
        and profile.runner.kind == launcher.runner
        and not profile.runner.launcher
        and profile.runner.runtime_profile == "gow-app"
    )


RESERVED_ENV = (
    "STREAMARR_LAUNCHER",
    "STREAMARR_SAVE_",
    "STREAMARR_RUNNER_PACKAGE",
    "STREAMARR_PROTON_PACKAGE",
    "STREAMARR_RUNTIME_PACKAGE",
    "STREAMARR_CONSOLE",
)


def launch_environment(
    app_env: dict[str, str] | None, profile: ContainerProfile | None
) -> dict[str, str] | None:
    """Keep the private report mount independent from user-supplied game settings."""
    env = {
        key: value
        for key, value in (app_env or {}).items()
        if not key.startswith(RESERVED_ENV)
    }
    if profile is not None and profile.launcher:
        launcher = BY_KEY[profile.launcher]
        if has_inventory(profile, launcher):
            env["STREAMARR_LAUNCHER"] = launcher.key
            env["STREAMARR_LAUNCHER_BINDING"] = str(binding_id(profile, launcher))
    return env or None


async def installations(
    user: User, profile: ContainerProfile, launcher: Launcher
) -> list[Installation] | None:
    if not has_inventory(profile, launcher):
        return None
    state = Path(os.environ.get("COORDINATOR_STATE_DIR", "/state/coordinator"))
    return await asyncio.to_thread(
        read_report, state, user.guid, binding_id(profile, launcher), launcher
    )


async def active_profiles(db: AsyncSession) -> dict[str, ContainerProfile]:
    rows = await db.scalars(
        select(ContainerProfile).where(
            ContainerProfile.launcher.is_not(None), ContainerProfile.available
        )
    )
    return {row.launcher: row for row in rows if row.launcher in BY_KEY}


async def steam_games(
    db: AsyncSession, user: User, permissions: EffectivePermissions
) -> list[dict] | None:
    """The explicit admin import and status share the private Steam inventory."""
    if not await permitted(db, user, permissions):
        return None
    launcher = BY_KEY["steam"]
    profile = await db.scalar(
        select(ContainerProfile).where(
            ContainerProfile.launcher == launcher.key, ContainerProfile.available
        )
    )
    if not profile:
        return None
    games = await installations(user, profile, launcher)
    if games is None:
        return None
    return [
        {"app_id": game.ref, "name": game.title, "installed": True} for game in games
    ]


async def catalog(
    db: AsyncSession, user: User, permissions: EffectivePermissions
) -> list[dict]:
    """All known launchers. Only the user's own enabled profiles have games."""
    if not await permitted(db, user, permissions):
        return []
    profiles = await active_profiles(db)
    cards = []
    for launcher in LAUNCHERS:
        profile = profiles.get(launcher.key)
        if profile is None:
            continue
        card = {
            **launcher.card(),
            "available": True,
            "library_sync": launcher.key in {*DIRECT_STORES, "steam"}
            and has_inventory(profile, launcher),
            "acknowledged": launcher.key
            in (user.gaming_preferences or {}).get("launcher_acknowledgements", ()),
            "games": [],
        }
        binding = binding_id(profile, launcher)
        games = await installations(user, profile, launcher)
        card["games"] = [
            {
                "guid": game.target(launcher, user.guid, binding),
                "title": game.title,
                "direct": game.direct_env() is not None,
            }
            for game in games or ()
        ]
        cards.append(card)
    return cards


async def published(
    db: AsyncSession, user: User, permissions: EffectivePermissions
) -> list[dict]:
    if not await permitted(db, user, permissions):
        return []
    enabled = await active_profiles(db)
    return [launcher.card() for launcher in LAUNCHERS if launcher.key in enabled]


async def resolve(
    db: AsyncSession,
    user: User,
    permissions: EffectivePermissions,
    launcher: Launcher,
    target: UUID,
) -> tuple[MediaItem, ContainerProfile]:
    """Recheck the grant and the server-side binding on every launch and reconnect."""
    profile = None
    if await permitted(db, user, permissions):
        profile = await db.scalar(
            select(ContainerProfile).where(
                ContainerProfile.launcher == launcher.key,
                ContainerProfile.available,
            )
        )
    if profile is None:
        raise HTTPException(404, "Launcher unavailable")
    title = launcher.title
    env: dict[str, str] = {}
    app_ref = None
    if target != launcher.guid:
        binding = binding_id(profile, launcher)
        games = await installations(user, profile, launcher)
        found = next(
            (
                game
                for game in games or ()
                if game.target(launcher, user.guid, binding) == target
            ),
            None,
        )
        direct = found.direct_env() if found else None
        if not found or not direct:
            raise HTTPException(404, "Installation unavailable")
        title = found.title
        if found.kind == "steam":
            # Use the same template substitution as a regular Steam title.
            app_ref = found.ref
            flags = (profile.env or {}).get("STEAM_STARTUP_FLAGS")
            if isinstance(flags, str) and "{app_ref}" in flags:
                direct.pop("STEAM_STARTUP_FLAGS")
        env.update(direct)
    item = MediaItem(
        guid=target,
        title=title,
        media_type=MediaType.GAMES,
        availability_status=AvailabilityStatus.AVAILABLE,
        created_at=profile.created_at,
        updated_at=profile.updated_at,
        extra_data={
            "launcher": launcher.key,
            "coordinator": {"env": env, "app_ref": app_ref},
        },
    )
    return item, profile
