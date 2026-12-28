"""Container-profile service — global CRUD plus launch-config resolution.

Container profiles describe how a "game" (a generic container) is launched
by Coordinator: the Docker image, the server-side ``runtime_profile`` Coordinator
resolves, and a shared, admin-controlled container environment (``env``).

Profiles are global (not per-user). Individual games reference a profile by
name or guid via ``extra_data.coordinator.profile`` and may override the image
(``extra_data.coordinator.docker_image``) or extend the env
(``extra_data.coordinator.env``) per-game.

The platform selects a built-in runner when the game has no explicit profile.
"""

import asyncio
import json
import logging
import os
import uuid
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.integrations.launchers import wine
from streamarr.integrations.launchers.catalog import BY_KEY, image_key, runner_image
from streamarr.modules.gaming.models.container_profile import ContainerProfile
from streamarr.modules.gaming.services.game_firmware import missing_system_files
from streamarr.modules.gaming.services.game_offerings import offered_platforms
from streamarr.modules.gaming.services.game_platforms import (
    PC_PACKAGE,
    STANDALONE_PROFILES,
    SUPPORTED_PLATFORMS,
    bios_dir_for,
    is_retro_platform,
    is_xbox_manifest,
    normalize_platform,
    platform_from_path,
    platform_label,
    platform_spec,
    profile_for_platform,
    requires_bios,
    retro_core_for,
)
from streamarr.modules.gaming.services.game_releases import (
    catalog_platforms,
    game_releases,
)
from streamarr.modules.gaming.services.roms import Rom
from streamarr.modules.gaming.services.runner_catalog import (
    BUILTINS,
    image_runner,
    runner_manifest,
)
from streamarr.modules.media.models.media import MediaFile, MediaItem, MediaType

logger = logging.getLogger(__name__)

DEFAULT_PROFILE_NAME = "linux"
_SEEDED_RETRO_IMAGE = "ghcr.io/luebke-dev/streamarr-retro:latest"


def metadata(profile: ContainerProfile) -> dict[str, Any]:
    """Resolve the same capabilities advertised inside the official images."""
    if getattr(profile, "runner_guid", None):
        if profile.runner is None:
            raise EmulatorSetupError("The launcher has no runner.")
        profile = profile.runner
    key = image_runner(profile.docker_image)
    if getattr(profile, "is_builtin", False):
        name = profile.kind if profile.kind in {"linux", "wine"} else profile.name
        if name in BUILTINS:
            key = name
    data = runner_manifest(key) if key else {}
    for field in ("platforms", "save_folders"):
        value = getattr(profile, field, None)
        if value:
            data[field] = value
    return data


def effective_image(profile: ContainerProfile) -> str:
    """Follow the installation's release only while the original builtin is untouched."""
    if getattr(profile, "runner_guid", None):
        if not profile.runner:
            raise EmulatorSetupError("The launcher's runner no longer exists.")
        profile = profile.runner
    if profile.is_builtin:
        key = profile.kind if profile.kind in {"linux", "wine"} else profile.name
        if key in BUILTINS and profile.docker_image == runner_image(key):
            return (
                os.getenv(f"STREAMARR_{image_key(key).upper()}_IMAGE", "").strip()
                or profile.docker_image
            )
    if (
        profile.docker_image == _SEEDED_RETRO_IMAGE
        and profile.name == "retro"
        and profile.is_builtin
    ):
        return (
            os.environ.get("STREAMARR_RETRO_IMAGE", "").strip() or profile.docker_image
        )
    return profile.docker_image or ""


def valid_image_reference(image: str) -> bool:
    """Use the same reference rules when editing a profile and launching a game."""
    return (
        0 < len(image) <= 255
        and not image.startswith(("-", "/", ":"))
        and not image.endswith("/")
        and "//" not in image
        and ".." not in image
        and all(ch.isascii() and (ch.isalnum() or ch in "._-/:@") for ch in image)
    )


# ── CRUD ────────────────────────────────────────────────────────────────────


def by_reference(items):
    """Resolve both profile names and UUIDs, preferring explicit names like launch."""
    items = list(items)
    return {str(p.guid): p for p in items} | {p.name: p for p in items}


async def list_profiles(db: AsyncSession) -> list[ContainerProfile]:
    """Return all container profiles ordered by name."""
    result = await db.execute(select(ContainerProfile).order_by(ContainerProfile.name))
    return list(result.scalars().all())


async def get_by_guid(
    db: AsyncSession, guid: str | uuid.UUID
) -> ContainerProfile | None:
    """Return a profile by its guid, or ``None``."""
    if isinstance(guid, str):
        try:
            guid = uuid.UUID(guid)
        except (ValueError, AttributeError):
            return None
    result = await db.execute(
        select(ContainerProfile)
        .where(ContainerProfile.guid == guid)
        .execution_options(populate_existing=True)
    )
    return result.scalar_one_or_none()


async def get_by_name(db: AsyncSession, name: str) -> ContainerProfile | None:
    """Return a profile by its unique name, or ``None``."""
    result = await db.execute(
        select(ContainerProfile)
        .where(ContainerProfile.name == name)
        .execution_options(populate_existing=True)
    )
    return result.scalar_one_or_none()


async def platform_runner(db: AsyncSession, key: str) -> ContainerProfile | None:
    # PC runners may have been seeded with a different name to preserve an
    # administrator's pre-existing profile. Explicit game references still use
    # the exact name or ID, including any such custom profile.
    if key not in {"linux", "wine"}:
        return await get_by_name(db, key)
    return await db.scalar(
        select(ContainerProfile)
        .where(
            ContainerProfile.is_builtin.is_(True),
            ContainerProfile.kind == key,
            ContainerProfile.runner_guid.is_(None),
        )
        .execution_options(populate_existing=True)
    )


async def create(
    db: AsyncSession,
    *,
    name: str,
    kind: str,
    docker_image: str,
    runtime_profile: str = "gow-app",
    env: dict[str, str] | None = None,
    is_builtin: bool = False,
    state_scope: str = "game",
    platforms: list[str] | None = None,
    save_folders: list[str] | None = None,
) -> ContainerProfile:
    """Create and persist a new container profile."""
    profile = ContainerProfile(
        name=name,
        kind=kind,
        docker_image=docker_image,
        runtime_profile=runtime_profile,
        env=env or {},
        is_builtin=is_builtin,
        state_scope=state_scope,
        platforms=platforms or [],
        save_folders=save_folders or [],
    )
    db.add(profile)
    await db.commit()
    await db.refresh(profile)
    return profile


async def update(
    db: AsyncSession, profile: ContainerProfile, **fields: Any
) -> ContainerProfile:
    """Update mutable fields of a profile and persist.

    Only the recognised, mutable attributes are applied; ``guid``,
    ``is_builtin`` and timestamps are ignored.
    """
    mutable = {
        "name",
        "kind",
        "docker_image",
        "runtime_profile",
        "env",
        "state_scope",
        "runner",
        "enabled",
        "platforms",
        "save_folders",
    }
    for key, value in fields.items():
        if key in mutable:
            setattr(profile, key, value)
    await db.commit()
    await db.refresh(profile)
    return profile


async def delete(db: AsyncSession, profile: ContainerProfile) -> None:
    """Delete a profile. Builtin profiles cannot be deleted."""
    if profile.is_builtin:
        raise ValueError("Builtin container profiles cannot be deleted")
    await db.delete(profile)
    await db.commit()


# ── Launch-config resolution ─────────────────────────────────────────────────


def _load_coordinator_extra(media_item: Any) -> dict[str, Any]:
    """Return the ``extra_data.coordinator`` dict for a media item (or ``{}``)."""
    raw = getattr(media_item, "extra_data", None)
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError:
            return {}
    if not isinstance(raw, dict):
        return {}
    coordinator = raw.get("coordinator")
    return coordinator if isinstance(coordinator, dict) else {}


def _clean_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _clean_env(value: Any) -> dict[str, str]:
    """Coerce a raw env mapping into a ``str→str`` dict, dropping bad entries."""
    if not isinstance(value, dict):
        return {}
    return {str(k): str(v) for k, v in value.items() if k is not None}


def _clean_mounts(value: Any) -> list[dict[str, Any]]:
    """Normalise a raw mounts list into validated ``{host,container,ro}`` dicts.

    Each entry must be a dict carrying an absolute host path and an absolute
    container target path. The canonical keys are ``host`` / ``container`` /
    ``ro``; the tolerant aliases ``source`` / ``target`` / ``read_only`` are
    accepted too. ``ro`` defaults to ``False``.

    Entries that aren't dicts, or whose host/container is missing, empty, or not
    an absolute path, are dropped **silently** — Streamarr validates only the
    *shape* of a mount here. The authoritative host-path allowlist (which host
    directories may actually be exposed) is enforced by Coordinator, not here.
    """
    if not isinstance(value, list):
        return []
    mounts: list[dict[str, Any]] = []
    for entry in value:
        if not isinstance(entry, dict):
            continue
        host = _clean_str(entry.get("host") if "host" in entry else entry.get("source"))
        container = _clean_str(
            entry.get("container") if "container" in entry else entry.get("target")
        )
        if not host or not container:
            continue
        if not (os.path.isabs(host) and os.path.isabs(container)):
            continue
        if "ro" in entry:
            ro = bool(entry["ro"])
        elif "read_only" in entry:
            ro = bool(entry["read_only"])
        else:
            ro = False
        mounts.append({"host": host, "container": container, "ro": ro})
    return mounts


APP_REF_PLACEHOLDER = "{app_ref}"


def _apply_app_ref(env: dict[str, str], app_ref: str | None) -> dict[str, str]:
    """Fill the per-game ``{app_ref}`` placeholder in profile/game env values.

    A profile carries its launch template ONCE (e.g.
    ``STEAM_STARTUP_FLAGS="-bigpicture steam://rungameid/{app_ref}"``) so every
    game shares the same env and only supplies its own ``app_ref`` (the Steam
    app id, a ROM path, …). Values whose placeholder can't be filled — no
    ``app_ref`` given — are dropped rather than left as a broken literal, so a
    profile game without a target falls back to the container's default
    behaviour (e.g. Steam Big Picture) instead of a malformed launch command.
    """
    result: dict[str, str] = {}
    for key, val in env.items():
        if APP_REF_PLACEHOLDER in val:
            if app_ref:
                result[key] = val.replace(APP_REF_PLACEHOLDER, app_ref)
            # else: drop this key — nothing to launch
        else:
            result[key] = val
    return result


# ── ROM launch derivation (libretro / retro profile) ─────────────────────────
#
# A retro game's ROM is a plain MediaFile in the games library — there is no
# importer stamping mounts/app_ref. At launch we derive both from the file:
# the ROM is a backend-container path under the games library (e.g.
# ``/library/games/snes/Chrono.sfc``); we rebase it to the real HOST path so
# the Docker daemon can bind-mount it into the sibling game container, mount the
# ROM's *directory* (so ``.cue``/``.bin`` and multi-disc siblings come along)
# read-only at ``/rom``, and set ``app_ref`` to the ROM's in-container path.

# Where the ROM directory is bind-mounted inside the retro container.
RETRO_ROM_CONTAINER_DIR = "/rom"

# Where the BIOS/firmware directory is bind-mounted inside the retro container.
# RetroArch's ``system_directory`` points here (see retroarch-kiosk.cfg), and
# cores look their BIOS up by bare filename inside it.
RETRO_SYSTEM_CONTAINER_DIR = "/system"

# ROM-set sub-directory holding the per-system BIOS folders. Overridable for
# collections that keep BIOS images elsewhere.
GAMES_BIOS_SUBDIR = os.environ.get("COORDINATOR_GAMES_BIOS_SUBDIR", "roms/bios")

# The games-library path as the BACKEND sees it (the plugin default).
GAMES_LIBRARY_CONTAINER = os.environ.get(
    "COORDINATOR_GAMES_LIBRARY_CONTAINER", "/library/games"
).rstrip("/")


def _games_library_host_root() -> str:
    """Host-side path of the games library (what the Docker daemon resolves).

    Use ``COORDINATOR_GAMES_LIBRARY_HOST`` on shared storage. Older source
    deployments derive the games directory from ``PROJECT_ROOT``.
    """
    explicit = os.environ.get("COORDINATOR_GAMES_LIBRARY_HOST", "").strip()
    if explicit:
        return explicit.rstrip("/")
    project_root = os.environ.get("PROJECT_ROOT", "/root/streamarr.media").rstrip("/")
    return f"{project_root}/data/library/games"


def _translate_library_path_to_host(file_path: str) -> str | None:
    """Rebase a backend games-library path onto the real host path.

    ``/library/games/snes/Chrono.sfc`` → ``{host_root}/snes/Chrono.sfc``.
    Returns ``None`` if ``file_path`` is not under the games-library root, so a
    stray absolute path is never blindly exposed as a bind mount.
    """
    root = GAMES_LIBRARY_CONTAINER
    p = os.path.normpath(file_path)
    if p != root and not p.startswith(root + "/"):
        return None
    return os.path.normpath(
        os.path.join(_games_library_host_root(), os.path.relpath(p, root))
    )


def configured_platform(env: dict | None, app_ref: str | None = None) -> str | None:
    """Classify a manually assigned ROM using the same evidence as the scanner."""
    values = env or {}
    path = values.get("RETRO_ROM") or values.get("STREAMARR_GAME_FILE") or app_ref
    return platform_from_path(_clean_str(path))


def configured_game_start(media_item: Any) -> bool:
    """A store or administrator-supplied command works without a library file."""
    config = _load_coordinator_extra(media_item)
    ref = _clean_str(config.get("profile"))
    if ref in STANDALONE_PROFILES:
        return False
    if ref == "retro":
        return bool(
            _clean_str(config.get("app_ref"))
            or _clean_env(config.get("env")).get("RETRO_ROM")
        )
    return bool(
        ref
        or _clean_str(config.get("docker_image"))
        or _clean_str(config.get("app_ref"))
    )


def game_profile_platform(game: Any) -> str:
    """Manual ROM configurations still use the scanner's platform classifier."""
    config = _load_coordinator_extra(game)
    return (
        configured_platform(
            _clean_env(config.get("env")), _clean_str(config.get("app_ref"))
        )
        or "pc"
    )


async def catalog_game_starts(
    db: AsyncSession,
) -> tuple[set[uuid.UUID], set[uuid.UUID]]:
    """Return configured starts and suppressed local games before row limits.

    The common unrestricted case keeps file checks in SQL. With an explicit
    platform filter a single inventory query handles even mixed-platform games.
    No file system access or per-card query is necessary.
    """
    allowed = await offered_platforms(db)
    disabled = {
        ref
        for name, guid in await db.execute(
            select(ContainerProfile.name, ContainerProfile.guid).where(
                ~ContainerProfile.available,
            )
        )
        for ref in (name, str(guid))
    }
    starts: set[uuid.UUID] = set()
    omitted: set[uuid.UUID] = set()
    games = select(MediaItem.guid, MediaItem.extra_data).where(
        MediaItem.media_type == MediaType.GAMES,
        MediaItem.extra_data["coordinator"].as_string().is_not(None),
    )
    if not disabled and allowed == SUPPORTED_PLATFORMS:
        games = games.where(~MediaItem.files.any(MediaFile.file_path != ""))
    for row in await db.execute(games):
        if configured_game_start(row):
            config = _load_coordinator_extra(row)
            slug = game_profile_platform(row)
            if _clean_str(config.get("profile")) in disabled or slug not in allowed:
                omitted.add(row.guid)
            else:
                starts.add(row.guid)
    if allowed != SUPPORTED_PLATFORMS:
        files = (
            select(MediaFile.media_item_guid, MediaFile.file_path, MediaFile.format)
            .join(MediaItem, MediaItem.guid == MediaFile.media_item_guid)
            .where(MediaItem.media_type == MediaType.GAMES, MediaFile.file_path != "")
        )
        matches: dict[uuid.UUID, bool] = {}
        for guid, path, fmt in await db.execute(files):
            if guid not in starts and not matches.get(guid):
                matches[guid] = platform_from_path(path, fmt) in allowed
        omitted.update(guid for guid, match in matches.items() if not match)
    return starts, omitted


async def available_platforms(
    db: AsyncSession, media_item: Any, permissions=None
) -> list[dict[str, Any]]:
    """Combine files with actual indexer offers. Metadata alone never enables Play."""
    guid = getattr(media_item, "guid", None)
    if guid is None or configured_game_start(media_item):
        return []

    paths = await db.execute(
        select(MediaFile.file_path, MediaFile.format).where(
            MediaFile.media_item_guid == guid
        )
    )
    installed = {slug for path, fmt in paths if (slug := platform_from_path(path, fmt))}
    from streamarr.modules.acquisition.services.acquisition import instant

    offers = await game_releases(db, guid) if await instant(db, media_item) else {}
    candidates = (installed | offers.keys()) & await offered_platforms(db, permissions)
    if not candidates:
        return []

    # Store installers must never become launch commands. Standalone runtimes
    # require a configured profile and a recognizable local file.
    runtimes = {profile_for_platform(slug) for slug in candidates}
    profiles = {
        name
        for name, kind in await db.execute(
            select(ContainerProfile.name, ContainerProfile.kind).where(
                ContainerProfile.name.in_(runtimes),
                ContainerProfile.available,
                ContainerProfile.launcher.is_(None),
                ContainerProfile.runtime_profile == "gow-app",
            )
        )
        if (name == "retro" and kind == "libretro")
        or (name in STANDALONE_PROFILES and kind == "emulator")
    }
    out: list[dict[str, Any]] = []
    for slug in candidates:
        runtime = profile_for_platform(slug)
        if runtime is None:
            continue
        spec = platform_spec(slug)
        downloaded = slug in installed
        launchable = runtime in profiles and (downloaded or runtime == "retro")
        if not launchable and slug not in offers and slug in STANDALONE_PROFILES:
            continue
        out.append(
            {
                "platform": slug,
                "label": platform_label(slug),
                "runtime": runtime,
                "experimental": bool(spec and spec.experimental),
                "downloaded": downloaded,
                "release_available": slug in offers,
                "can_launch": launchable,
            }
        )
    out.sort(key=lambda e: (not e["downloaded"], not e["can_launch"], e["label"]))
    return out


async def permitted_game(
    db: AsyncSession, game, permissions, *, installed=False
) -> bool:
    """Check a title before dispatch. The resolved platform is checked again on launch."""
    from streamarr.modules.gaming.services.game_offerings import platform_allowed

    if getattr(permissions, "game_platforms", None) is None:
        return True
    if configured_game_start(game):
        return platform_allowed(permissions, game_profile_platform(game))
    options = await available_platforms(db, game, permissions)
    if installed:
        return any(p["downloaded"] and p["can_launch"] for p in options)
    return bool(options) or bool(
        await catalog_platforms(db, game.guid) & set(permissions.game_platforms)
    )


async def _default_profile_name(
    db: AsyncSession, media_item: Any, permissions=None
) -> str:
    """Prefer a playable local file, then an offered release, then IGDB metadata."""
    guid = getattr(media_item, "guid", None)
    if guid is None:
        return DEFAULT_PROFILE_NAME
    allowed = await offered_platforms(db, permissions)
    # Use the same ordering as _derive_rom_launch for multi-platform titles.
    paths = await db.execute(
        select(MediaFile.file_path, MediaFile.format)
        .where(MediaFile.media_item_guid == guid)
        .order_by(MediaFile.file_name, MediaFile.guid)
    )
    for path, fmt in paths:
        slug = platform_from_path(path, fmt)
        if slug and slug != "pc" and slug in allowed:
            return profile_for_platform(slug) or DEFAULT_PROFILE_NAME
    if any(
        is_retro_platform(slug)
        for slug in (await game_releases(db, guid)).keys() & allowed
    ):
        return "retro"
    if any(
        is_retro_platform(slug) for slug in await catalog_platforms(db, guid) & allowed
    ):
        return "retro"
    return DEFAULT_PROFILE_NAME


async def _derive_rom_launch(
    db: AsyncSession,
    media_item: Any,
    selected_platform: str | None = None,
    selected_rom: Rom | None = None,
    permissions=None,
) -> tuple[dict[str, Any] | None, str | None, str | None, str | None]:
    """Derive ``(rom_mount, app_ref, retro_core, platform)`` from a game's ROM.

    Returns all-``None`` when the item has no readable ROM file under the games
    library, so the caller falls back to no ROM (the container then reports a
    missing ``RETRO_ROM`` rather than launching something wrong).

    The core is resolved here (from the ROM's path, i.e. its ROM-set directory
    plus extension) instead of leaving it to the container's extension guess:
    ambiguous extensions like ``.bin`` are Atari 2600 *and* Mega Drive, and only
    the backend knows which ROM set the file came from.
    """
    guid = getattr(media_item, "guid", None)
    if guid is None:
        return None, None, None, None
    allowed = await offered_platforms(db, permissions)
    if selected_platform is not None and selected_platform not in allowed:
        raise EmulatorSetupError("This platform is disabled in the Games library.")
    if selected_rom is not None:
        if selected_rom.platform != selected_platform or not await asyncio.to_thread(
            Path(selected_rom.path).is_file
        ):
            raise EmulatorSetupError(
                "Selected ROM is unavailable. Select another version on the game page."
            )
        mount = await asyncio.to_thread(
            _mount_game, selected_rom.path, selected_platform
        )
        if mount[0] is None:
            raise EmulatorSetupError("Selected ROM is outside the games library.")
        return mount
    result = await db.execute(
        select(MediaFile.file_path)
        .where(
            MediaFile.media_item_guid == guid,
            MediaFile.format.is_distinct_from(PC_PACKAGE),
        )
        .order_by(MediaFile.file_name, MediaFile.guid)
    )
    paths = [p for p in (_clean_str(p) for p in result.scalars().all()) if p]

    # With a chosen platform, mount the file that matches it (a game may hold
    # several per-platform files); otherwise take the first.
    def matches(path):
        slug = platform_from_path(path)
        return bool(
            slug in allowed
            and slug != "pc"
            and (not selected_platform or slug == selected_platform)
        )

    file_path = next((p for p in paths if matches(p)), None)
    if not file_path:
        return None, None, None, None
    return await asyncio.to_thread(_mount_game, file_path, selected_platform)


def _mount_game(file_path, selected_platform):
    if os.path.realpath(file_path) != os.path.normpath(file_path):
        raise EmulatorSetupError("A game file must not traverse symlinks.")
    if is_xbox_manifest(file_path):
        parent = Path(file_path).parent
        if parent == Path(GAMES_LIBRARY_CONTAINER) or normalize_platform(
            parent.parent.name
        ) != platform_from_path(file_path):
            raise EmulatorSetupError("Use a separate directory for each Xbox title.")
    host_path = _translate_library_path_to_host(file_path)
    if not host_path:
        return None, None, None, None
    mount = {
        "host": os.path.dirname(host_path),
        "container": RETRO_ROM_CONTAINER_DIR,
        "ro": True,
    }
    app_ref = f"{RETRO_ROM_CONTAINER_DIR}/{os.path.basename(host_path)}"
    platform = selected_platform or platform_from_path(file_path)
    core = retro_core_for(platform)
    return mount, app_ref, core, platform


class EmulatorSetupError(ValueError):
    """The game's system files or runtime are missing or inconsistent."""


def _bios_mount(platform: str | None) -> dict[str, Any] | None:
    """Bind mount for a platform's BIOS directory, or ``None`` if not needed.

    Only the requested platform is mounted, never the entire BIOS library.
    BIOS scope is independent of whether the core also has an HLE fallback.

    Existence is checked through the BACKEND's view of the library
    (``/library/games/…``); the mount itself carries the HOST path, because the
    Docker daemon — not this process — resolves bind sources.
    """

    bios_dir = bios_dir_for(platform)
    if not bios_dir:
        return None

    container_dir = os.path.normpath(
        os.path.join(GAMES_LIBRARY_CONTAINER, GAMES_BIOS_SUBDIR, bios_dir)
    )
    if os.path.realpath(container_dir) != container_dir:
        return None
    if not os.path.isdir(container_dir):
        logger.info(
            "Game platform %s needs a BIOS but %s does not exist; launching without it",
            platform,
            container_dir,
        )
        return None

    host_dir = _translate_library_path_to_host(container_dir)
    if not host_dir:
        return None

    return {
        "host": host_dir,
        "container": RETRO_SYSTEM_CONTAINER_DIR,
        "ro": True,
    }


def _system_mount(platform: str | None):
    mount = _bios_mount(platform)
    if platform and requires_bios(platform):
        folder = Path(GAMES_LIBRARY_CONTAINER, GAMES_BIOS_SUBDIR, platform)
        if not mount or missing_system_files(platform, folder):
            raise EmulatorSetupError(
                f"Provide the required {platform_label(platform)} system files under {GAMES_BIOS_SUBDIR}/{platform}."
            )
    return mount


async def _emulator_config(
    db,
    media_item,
    profile,
    app_ref,
    selected_platform,
    selected_rom=None,
    permissions=None,
):
    derived_mounts: list[dict[str, Any]] = []
    derived_env: dict[str, str] = {}
    rom_platform = selected_platform
    if profile.kind in ("libretro", "emulator") and not app_ref:
        rom_mount, rom_app_ref, rom_core, rom_platform = await _derive_rom_launch(
            db, media_item, selected_platform, selected_rom, permissions
        )
        if profile.kind == "emulator" and (
            not rom_app_ref
            or rom_platform
            not in (metadata(profile).get("platforms") or [profile.name])
        ):
            raise EmulatorSetupError("No matching local game for this emulator.")
        if rom_app_ref:
            if profile.kind == "libretro" and not rom_core:
                raise EmulatorSetupError(
                    "This platform requires a separate emulator profile."
                )
            app_ref = rom_app_ref
            derived_mounts = [rom_mount]
            # Pin the core explicitly; the container's extension fallback can't
            # tell an Atari 2600 .bin from a Mega Drive one.
            if rom_core:
                derived_env["RETRO_CORE"] = rom_core
            # Hand the emulator only its platform-specific firmware, read-only.
            bios_mount = await asyncio.to_thread(_system_mount, rom_platform)
            if bios_mount:
                derived_mounts.append(bios_mount)
            if profile.kind == "emulator":
                derived_env["STREAMARR_GAME_FILE"] = rom_app_ref

    return app_ref, derived_mounts, derived_env, rom_platform


def _runtime_for(profile, per_game_image, per_game_mounts) -> ContainerProfile:
    """A managed store always inherits the selected runner image and protocol."""
    managed = getattr(profile, "runner_guid", None) is not None
    if not getattr(profile, "available", True):
        raise EmulatorSetupError(
            "This runner or launcher is disabled in the Games library."
        )
    if bool(getattr(profile, "launcher", None)) != managed:
        raise EmulatorSetupError("A launcher requires a runner binding.")
    if managed:
        store = BY_KEY.get(profile.launcher or "")
        if not store or not profile.runner or profile.runner.kind != store.runner:
            raise EmulatorSetupError("No compatible runner for this launcher.")
        if per_game_image or per_game_mounts:
            raise EmulatorSetupError(
                "Store games must use their configured runner and home."
            )
    return profile.runner if managed else profile


def _runner_storage(runner, profile, platform, per_game_image, core=None) -> dict:
    """Only trusted per-game profiles may turn a folder into a save source."""
    capabilities = metadata(runner)
    declared = capabilities.get("platforms")
    if declared and platform and platform not in declared:
        raise EmulatorSetupError("The selected runner does not support this platform.")
    private = capabilities.get("private_systems", {}).get(
        core or retro_core_for(platform)
    )
    if private and profile.state_scope != "game":
        raise EmulatorSetupError("This emulator needs a private per-game profile.")
    if per_game_image or profile.launcher or profile.state_scope != "game":
        return {}
    storage = {}
    if profile.kind in ("libretro", "emulator"):
        storage["emulator"] = profile.kind
    folders = list(capabilities.get("save_folders") or [])
    if private:
        folders.append(private["save_folder"])
    if folders:
        storage["folders"] = folders
    return storage


async def resolve_launch_config(
    db: AsyncSession,
    media_item: Any,
    selected_platform: str | None = None,
    *,
    launcher_profile: ContainerProfile | None = None,
    selected_rom: Rom | None = None,
    permissions=None,
) -> dict[str, Any]:
    """Resolve the effective launch config for a game.

    ``selected_platform`` is the player's chosen platform (see
    :func:`available_platforms`); when given it decides the container profile
    (``retro`` for a console, ``wine`` for PC) and which per-platform file is
    mounted, overriding the per-game/default profile.

    Returns
    ``{"docker_image", "runtime_profile", "app_env", "app_mounts",
    "state_scope", "profile_name"}`` where:

    - The profile is chosen from ``extra_data.coordinator.profile`` (name OR
      guid), falling back to the platform default. If no
      matching profile exists, degrades gracefully (image from per-game
      override or ``None``, ``runtime_profile`` ``None`` so the caller's
      default applies).
    - ``docker_image`` = per-game override (``extra_data.coordinator.docker_image``)
      OR ``profile.docker_image``.
    - ``runtime_profile`` = ``profile.runtime_profile`` (or ``None`` when no
      profile resolved).
    - ``app_env`` = ``{**profile.env, **per_game_env}`` (per-game wins).
      Only profile + game env are merged here; the system layer is set by
      the Coordinator service itself.
    - ``app_mounts`` = profile-level mounts (read from ``profile.mounts`` via
      ``getattr`` if the model ever grows the field; empty otherwise) followed
      by per-game mounts (``extra_data.coordinator.mounts``). Each entry is
      normalised/validated to ``{"host", "container", "ro"}`` (absolute paths
      required, invalid entries dropped silently). Sanctioned host→container
      binds (e.g. a Wine game folder); the real host-path allowlist is enforced
      by Coordinator.
    - ``state_scope`` = the resolved profile's persistent-state scope
      (``"game"`` or ``"user"``); ``"game"`` when no profile resolved. The
      caller uses it to derive the ``/home/retro`` mount key so a
      user-scoped profile (e.g. ``steam``) shares one state across all of a
      user's games.
    - ``profile_name`` = the resolved profile's canonical name (or ``None``
      when no profile resolved). Used with ``state_scope == "user"`` to build
      a stable per-user state key (see :func:`compute_app_id`), so every game
      resolving to the same profile — whether it referenced it by name or by
      guid — shares one key.
    """
    game_config = _load_coordinator_extra(media_item)

    per_game_image = _clean_str(game_config.get("docker_image"))
    per_game_env = _clean_env(game_config.get("env"))
    # Sanctioned per-game host→container mounts (e.g. a Wine game folder).
    per_game_mounts = _clean_mounts(game_config.get("mounts"))
    # Per-game launch target (e.g. Steam app id) substituted into the
    # profile's `{app_ref}` launch template so the profile holds the launch
    # command once and each game supplies only its own id.
    app_ref = _clean_str(game_config.get("app_ref"))

    profile: ContainerProfile | None = None
    ref = _clean_str(game_config.get("profile"))
    selected_platform = _clean_str(selected_platform)
    requested = ref
    if selected_rom and (
        launcher_profile
        or app_ref
        or (ref and ref not in STANDALONE_PROFILES and ref != "retro")
    ):
        raise EmulatorSetupError("The launch profile no longer supports ROM selection.")
    if launcher_profile is not None:
        # Already resolved and authorized by the server. Never let a platform
        # choice replace that binding with a different emulator or store.
        profile = launcher_profile
    elif selected_platform and not (selected_platform == "pc" and ref):
        # A PC title keeps its chosen native, Wine, Proton or store profile.
        # The player picked a platform (N64 / PC / …): it decides the runtime.
        requested = profile_for_platform(selected_platform)
        if not requested:
            raise EmulatorSetupError("Unknown game platform.")
        profile = await platform_runner(db, requested)
    elif ref:
        profile = await get_by_name(db, ref)
        if profile is None:
            profile = await get_by_guid(db, ref)
    else:
        # No explicit per-game profile: pick a sensible default from the game's
        # platform. A console game (N64/SNES/…) defaults to the retro container,
        # not a PC runner. Store games carry an explicit profile so they
        # never reach this branch.
        requested = await _default_profile_name(db, media_item, permissions)
        profile = await platform_runner(db, requested)

    if requested in STANDALONE_PROFILES and launcher_profile is None:
        if (
            not profile
            or profile.kind != "emulator"
            or profile.launcher
            or profile.runtime_profile != "gow-app"
        ):
            raise EmulatorSetupError(
                f"Configure the {requested} emulator profile in Administration first."
            )
        selected_platform = requested
        if per_game_image or per_game_mounts or app_ref or per_game_env:
            raise EmulatorSetupError(
                "Standalone games require the administrator's unmodified profile."
            )

    if profile is None:
        if selected_rom:
            raise EmulatorSetupError("The selected emulator profile is not configured.")
        # No profile resolved: preserve legacy behaviour — image is whatever
        # the per-game override says (possibly None), runtime_profile falls to
        # the caller's default, and only the per-game env applies.
        return {
            "docker_image": per_game_image,
            "runtime_profile": None,
            "app_env": _apply_app_ref(per_game_env, app_ref),
            "app_mounts": per_game_mounts,
            "state_scope": "game",
            "profile_name": None,
        }

    if selected_rom and (profile.kind not in ("libretro", "emulator") or app_ref):
        raise EmulatorSetupError("This profile does not support selecting a ROM.")
    runner = _runtime_for(profile, per_game_image, per_game_mounts)
    profile_env = {**_clean_env(runner.env), **_clean_env(profile.env)}
    # Profile-level mounts (optional; the ContainerProfile model may not carry
    # the field yet). Profile mounts come first, per-game mounts after.
    profile_mounts = _clean_mounts(getattr(profile, "mounts", None))
    state_scope = _clean_str(getattr(profile, "state_scope", None)) or "game"

    # libretro (retro) games carry no importer-stamped app_ref/mounts — the ROM
    # is a plain MediaFile in the games library. Derive the ROM bind mount + the
    # in-container ROM path (app_ref) from the file itself, unless the game
    # already supplies an explicit app_ref (manual override).
    app_ref, derived_mounts, derived_env, rom_platform = await _emulator_config(
        db, media_item, profile, app_ref, selected_platform, selected_rom, permissions
    )

    env = _apply_app_ref({**profile_env, **derived_env, **per_game_env}, app_ref)
    if profile.kind in ("libretro", "emulator") and not rom_platform:
        rom_platform = configured_platform(env, app_ref)
    platform = rom_platform or selected_platform
    if not platform and profile.kind not in ("libretro", "emulator"):
        platform = "pc"
    storage = _runner_storage(
        runner, profile, platform, per_game_image, env.get("RETRO_CORE")
    )
    return {
        "docker_image": per_game_image or effective_image(profile),
        **({"save_storage": storage} if storage else {}),
        "runtime_profile": runner.runtime_profile,
        **({"launcher_binding": profile} if profile.launcher else {}),
        **({"platform": rom_platform} if rom_platform else {}),
        "app_env": env,
        "app_mounts": [*profile_mounts, *derived_mounts, *per_game_mounts],
        "state_scope": state_scope,
        "profile_name": profile.name,
    }


# ── App-id (persistent-state key) computation ────────────────────────────────

# Characters allowed in the user-scoped key's profile-name suffix. Profile
# names are admin-authored free text, so we slug them down to an ascii-safe,
# deterministic token before using them in a container/mount key.
_APP_ID_NAME_ALLOWED = frozenset(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-"
)


def compute_app_id(
    user_guid: str,
    game_guid: str,
    state_scope: str,
    profile_name: str | None = None,
) -> str:
    """Derive the persistent-state key mounted as ``/home/retro`` at launch.

    - ``state_scope == "user"``: a stable per-user key that OMITS the game
      guid, so every game a user launches on this profile shares one state
      (a single Steam login + one shared library). The key is
      ``f"{user_guid}-{slug(profile_name)}"``; the profile name is slugged to
      an ascii-safe token (fallback ``"app"``) so it's safe as a mount key.
    - any other scope (``"game"``): the legacy per-user-per-game key
      ``f"{user_guid}-{game_guid}"``, keeping each game's state isolated.

    Pure and deterministic; ``user_guid``/``game_guid`` are guids (already
    ascii-safe).
    """
    if state_scope == "user":
        slug = "".join(ch for ch in (profile_name or "") if ch in _APP_ID_NAME_ALLOWED)
        return f"{user_guid}-{slug or 'app'}"
    return f"{user_guid}-{game_guid}"


# Stored in the existing profile/game overlay. These keys are consumed by
# Streamarr before launch and never sent to the game environment.
RUNNER_LIMITS = {
    "STREAMARR_CPU_MILLIS": ("cpu_millis", 250, 256000),
    "STREAMARR_MEMORY_MB": ("memory_mb", 512, 1048576),
    "STREAMARR_MAX_FPS": ("fps", 15, 120),
    "STREAMARR_MAX_KBPS": ("bitrate_kbps", 500, 150000),
}


def validate_settings(env: dict[str, str]) -> None:
    runner_limits(env)
    if "STREAMARR_WINE_VERSION" in env:
        if env["STREAMARR_WINE_VERSION"] not in wine.VERSIONS:
            raise ValueError("Select an available Wine version.")
        if env.get("STREAMARR_GE_PROTON") == "1":
            raise ValueError("Select either Wine or GE-Proton.")


def runner_limits(env: dict[str, str]) -> dict[str, int]:
    limits = {}
    for key, (name, low, high) in RUNNER_LIMITS.items():
        if key not in env:
            continue
        value = env[key]
        if (
            not isinstance(value, str)
            or not value.isascii()
            or not value.isdigit()
            or len(value) > 7
            or not low <= int(value) <= high
        ):
            raise ValueError(f"{key} must be an integer between {low} and {high}")
        limits[name] = int(value)
    return limits


async def referenced_games(db: AsyncSession, profile: ContainerProfile) -> int:
    from sqlalchemy import func

    from streamarr.modules.media.models.media import MediaItem, MediaType

    return (
        await db.scalar(
            select(func.count())
            .select_from(MediaItem)
            .where(
                MediaItem.media_type == MediaType.GAMES,
                MediaItem.extra_data["coordinator"]["profile"]
                .as_string()
                .in_([str(profile.guid), profile.name]),
            )
        )
        or 0
    )
