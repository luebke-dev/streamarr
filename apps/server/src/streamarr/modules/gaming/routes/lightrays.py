"""Lightrays cloud-gaming API — launch / stop / stats for game streaming sessions."""

import logging
import os
import time
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select

from streamarr.api.dependencies import (
    CurrentSuperuser,
    CurrentUser,
    DatabaseSession,
    UserPermissionsDep,
)
from streamarr.integrations.steam.importer import import_steam_games
from streamarr.integrations.steam.library import read_steam_library
from streamarr.modules.admin.services.admin_playbacks import (
    history_entry,
    playback_changed,
    playback_ref,
)
from streamarr.modules.gaming.routes.game_push import queue_sync, session_cards
from streamarr.modules.gaming.routes.game_push import router as push_router
from streamarr.modules.gaming.services.container_profiles import (
    available_platforms,
    compute_app_id,
    resolve_launch_config,
)
from streamarr.modules.gaming.services.game_push import (
    INACTIVITY_KEY as _INACTIVITY_KEY,
)
from streamarr.modules.gaming.services.game_push import InactivitySettings
from streamarr.modules.gaming.services.game_push import (
    inactivity_settings as _inactivity_settings,
)
from streamarr.modules.gaming.services.lightrays import (
    create_lightrays_token,
    get_session_record,
    get_stats,
    launch_session,
    monitored_sessions,
    owned_sessions,
    release_session,
    release_session_slot,
    reserve_session_slot,
    session_websocket_url,
    stop_session,
    update_session_context,
)
from streamarr.modules.link.services.cloud import game_ice
from streamarr.modules.media.models.media import MediaItem, MediaType
from streamarr.modules.media.services.media import MediaService
from streamarr.modules.media.services.media_access import require_media_play_access
from streamarr.modules.playback.services.viewing_history import ViewingHistoryService
from streamarr.modules.settings.services.store import SettingsService
from streamarr.modules.setup.services.setup_graphics import resolve_gpu
from streamarr.modules.users.models.user import User

logger = logging.getLogger(__name__)

router = APIRouter()
router.include_router(push_router)

# Root of the Lightrays persistent-state dir, mounted (read-only) into the
# backend by the compose stack. Lightrays lays out per-app state under
# ``{LIGHTRAYS_STATE_DIR}/apps_state/<app_id>`` and mounts each as the
# container's ``/home/retro``. The user-scoped ``steam`` profile shares one
# app_id per user (``<user_guid>-steam``; see
# :func:`container_profiles.compute_app_id`), so that dir holds the user's
# single Steam install + login we read the library from. Override with the
# ``LIGHTRAYS_STATE_DIR`` env var; the default mirrors the compose value.
LIGHTRAYS_STATE_DIR = os.environ.get("LIGHTRAYS_STATE_DIR", "/state/lightrays")


def _user_steam_state_dir(user_guid: str) -> str:
    """Resolve the on-disk Steam persistent-state dir for a user.

    Mirrors the ``<user_guid>-steam`` app_id the user-scoped steam profile
    launches with, so the import reads exactly the state a launched Steam
    session persisted.
    """
    return os.path.join(LIGHTRAYS_STATE_DIR, "apps_state", f"{user_guid}-steam")


def _steam_dir_exists(path: str) -> bool:
    """Whether the resolved Steam state dir exists (isolated for testability)."""
    return os.path.isdir(path)


# ── Request / Response schemas ──────────────────────────────────────────────


class LaunchRequest(BaseModel):
    width: int = Field(default=1920, ge=64, le=7680)
    height: int = Field(default=1080, ge=64, le=4320)
    fps: int = Field(default=60, ge=15, le=120)
    bitrate_kbps: int = Field(default=10000, ge=500, le=150000)
    controllers: int = Field(default=1, ge=1, le=4)
    packet_size: int = Field(default=1200, ge=576, le=1400)
    audio_channels: Literal[2, 6, 8] = 2
    # Player-chosen platform slug (n64/snes/pc/…). Decides the runtime + which
    # per-platform file is launched. None = auto-derive from the game.
    platform: str | None = Field(default=None, max_length=32)


class GamePlatform(BaseModel):
    platform: str
    label: str
    runtime: str
    downloaded: bool
    release_available: bool


class LaunchResponse(BaseModel):
    session_id: str
    websocket_url: str
    ws_ticket: str = ""
    ice_servers: list[dict[str, Any]] = []


class SessionRequest(BaseModel):
    session_id: str


class ReconnectRequest(SessionRequest):
    resume: bool = False
    width: int | None = Field(default=None, ge=64, le=8192)
    height: int | None = Field(default=None, ge=64, le=8192)
    mode: Literal["reconnect", "join", "takeover"] = "reconnect"
    media_id: UUID | None = None


class SteamImportResponse(BaseModel):
    created: int
    updated: int
    skipped: int
    read: int
    items: list[str] = []


class SteamStatusResponse(BaseModel):
    linked: bool
    games: int


def _validate_lightrays_docker_image(value: Any) -> str | None:
    if value is None:
        return None
    image = str(value).strip()
    if not image:
        return None
    allowed = set("._-/:@")
    if (
        len(image) > 255
        or image.startswith(("-", "/", ":"))
        or image.endswith("/")
        or "//" in image
        or ".." in image
        or not all(ch.isascii() and (ch.isalnum() or ch in allowed) for ch in image)
    ):
        raise HTTPException(status_code=400, detail="Invalid Lightrays Docker image")
    return image


# D-pad mode → RetroArch input_playerN_analog_dpad_mode value.
_DPAD_MODE_TO_RETROARCH = {"dpad": "0", "left_analog": "1", "right_analog": "2"}


def _controller_env(gaming_prefs: dict[str, Any]) -> dict[str, str]:
    """Translate a user's controller prefs into RETRO_* container env.

    Only well-formed values are emitted; the retro container turns these into a
    RetroArch input override (deadzone + D-pad mode). Non-retro images ignore
    them. Returns an empty dict when nothing is configured.
    """
    env: dict[str, str] = {}
    deadzone = gaming_prefs.get("analog_deadzone")
    if deadzone is not None:
        try:
            dz = float(deadzone)
        except (TypeError, ValueError):
            dz = None
        if dz is not None and 0.0 <= dz <= 0.5:
            env["RETRO_ANALOG_DEADZONE"] = f"{dz:.2f}"
    dpad = gaming_prefs.get("dpad_mode")
    if dpad in _DPAD_MODE_TO_RETROARCH:
        env["RETRO_DPAD_MODE"] = _DPAD_MODE_TO_RETROARCH[dpad]
    return env


async def _safe_release_slot(user_id: str, token: str) -> None:
    """Best-effort release of a reservation slot; never raise into the caller."""
    try:
        await release_session_slot(user_id, token)
    except Exception as exc:
        logger.warning("Failed to release lightrays reservation slot: %s", exc)


# ── Endpoints ───────────────────────────────────────────────────────────────


@router.post("/preflight/{media_id}")
async def game_preflight(
    media_id: UUID,
    request: Request,
    response: Response,
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
):
    """Check remote gaming access and ICE before allocating a GPU session."""
    response.headers["Cache-Control"] = "private, no-store"
    if request.headers.get("x-streamarr-remote") != "1":
        return {"ice_servers": []}
    if not permissions or permissions.max_game_streams <= 0:
        raise HTTPException(403, "Game streaming disabled")
    item = await MediaService(db).get_by_id(media_id)
    if not item or item.media_type != MediaType.GAMES:
        raise HTTPException(404, "Game not found")
    require_media_play_access(current_user, permissions, item)
    user_id = str(current_user.guid)
    _, ice = await owned_sessions(user_id)
    return {"ice_servers": await game_ice(user_id, None, ice, via_link=True)}


def _input_preferences(gaming_prefs: dict) -> tuple[str | None, float | None]:
    keyboard_layout = gaming_prefs.get("keyboard_layout")
    if keyboard_layout is not None:
        keyboard_layout = str(keyboard_layout)
        if (
            not keyboard_layout
            or len(keyboard_layout) > 32
            or not all(ch.isalnum() or ch in "-_" for ch in keyboard_layout)
        ):
            raise HTTPException(status_code=400, detail="Invalid keyboard layout")
    mouse_speed = gaming_prefs.get("mouse_speed")
    if mouse_speed is not None:
        try:
            mouse_speed = float(mouse_speed)
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail="Invalid mouse speed") from exc
        if not 0.1 <= mouse_speed <= 5.0:
            raise HTTPException(status_code=400, detail="Invalid mouse speed")
    return keyboard_layout, mouse_speed


async def _request_rom(db, media_item, current_user, dl_platform):
    # Acquire a release for the chosen platform specifically (so a
    # multi-platform title grabs the N64 ROM, not the 3DS remake / PC port).
    if not dl_platform:
        retro = [
            p["platform"]
            for p in await available_platforms(db, media_item)
            if p["runtime"] == "retro"
        ]
        dl_platform = retro[0] if retro else None
    try:
        from streamarr.modules.acquisition.tasks import auto_download_media_item

        await auto_download_media_item.kiq(
            str(media_item.guid),
            None,
            str(current_user.guid),
            platform=dl_platform,
        )
    except Exception as exc:
        logger.warning("Failed to enqueue game download for %s: %s", media_item.guid, exc)
    raise HTTPException(
        status_code=409,
        detail="Game is being downloaded — try Play again shortly.",
    )


async def _reserve_game_slot(user_id: str, max_game_streams: int) -> str:
    # Atomically reserve a concurrency slot. ``None`` means the user is
    # already at the cap. The reservation counts toward the cap until the
    # real session record replaces it, closing the count→check→launch race.
    reservation = await reserve_session_slot(user_id, max_game_streams)
    if reservation is None:
        try:
            await owned_sessions(user_id)
            reservation = await reserve_session_slot(
                user_id, max_game_streams
            )
        except Exception:
            logger.warning("Cannot reconcile game slots", exc_info=True)
    if reservation is None:
        raise HTTPException(
            status_code=429,
            detail=f"Maximum concurrent game streams reached ({max_game_streams}). Stop another session first.",
        )
    return reservation


@router.post("/launch/{media_id}", response_model=LaunchResponse)
async def lightrays_launch(
    media_id: UUID,
    body: LaunchRequest,
    request: Request,
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
):
    """Launch a Lightrays XFCE desktop session for a game."""
    media_service = MediaService(db)
    media_item = await media_service.get_by_id(media_id)
    if not media_item:
        raise HTTPException(status_code=404, detail="Media not found")

    if media_item.media_type != MediaType.GAMES:
        raise HTTPException(
            status_code=400,
            detail="Lightrays streaming is only available for games",
        )
    require_media_play_access(current_user, permissions, media_item)

    # Enforce permissions.max_game_streams. ``0`` means streaming is fully
    # disabled for this user; a positive cap blocks launches once that
    # many sessions are already running. The actual count→check→reserve is
    # done atomically just before launch (see reserve_session_slot below) to
    # avoid a TOCTOU race between two concurrent launches.
    max_game_streams = permissions.max_game_streams if permissions else 0
    if max_game_streams <= 0:
        raise HTTPException(
            status_code=403,
            detail="Game streaming is not allowed for your account.",
        )

    gaming_prefs = current_user.gaming_preferences or {}
    keyboard_layout, mouse_speed = _input_preferences(gaming_prefs)

    # Resolve the effective launch config from the game's container profile
    # (extra_data.lightrays.profile) merged with any per-game overrides. When a
    # game references no profile this falls back to the builtin "steam" profile,
    # preserving today's image/runtime_profile behaviour. The resulting Docker
    # image still goes through the same admin-gated validation as before.
    launch_config = await resolve_launch_config(db, media_item, body.platform)
    docker_image = _validate_lightrays_docker_image(launch_config.get("docker_image"))
    runtime_profile = launch_config.get("runtime_profile")
    app_env = launch_config.get("app_env") or None

    # A retro game with no ROM for the chosen platform can't launch — the ROM
    # isn't downloaded yet. Kick off the acquisition and tell the player to
    # retry, instead of booting an empty emulator.
    if launch_config.get("profile_name") == "retro" and not (app_env or {}).get(
        "RETRO_ROM"
    ):
        await _request_rom(db, media_item, current_user, body.platform)
    # Per-user controller settings (retro container reads RETRO_* to build a
    # RetroArch input override). Harmless to non-retro images, which ignore them.
    controller_env = _controller_env(gaming_prefs)
    if controller_env:
        app_env = {**(app_env or {}), **controller_env}
    # Sanctioned host→container bind mounts merged from the container profile +
    # per-game config. Already normalised/validated to {host,container,ro} by
    # resolve_launch_config; Lightrays enforces the host-path allowlist.
    app_mounts = launch_config.get("app_mounts") or None

    # Derive the persistent-state key (mounted as /home/retro). A "user"-scoped
    # profile (e.g. steam) shares ONE state per user across all of that user's
    # games — a single Steam login + one shared library — while a "game"-scoped
    # profile keeps the legacy per-user-per-game isolation.
    app_id = compute_app_id(
        user_guid=str(current_user.guid),
        game_guid=str(media_item.guid),
        state_scope=launch_config.get("state_scope") or "game",
        profile_name=launch_config.get("profile_name"),
    )

    reservation = await _reserve_game_slot(str(current_user.guid), max_game_streams)

    try:
        # Passing ``media_id`` makes launch + Redis bookkeeping atomic inside
        # launch_session: it records the session and rolls the Lightrays
        # launch back if recording fails, so no orphaned GPU session is left
        # behind. This is the single record_session path.
        data = await launch_session(
            render_node=resolve_gpu(await SettingsService(db).get("lightrays.render_node"), "gaming"),
            title=media_item.title or "Game",
            width=body.width,
            height=body.height,
            fps=body.fps,
            bitrate_kbps=body.bitrate_kbps,
            controllers=body.controllers,
            packet_size=body.packet_size,
            audio_channels=body.audio_channels,
            user_id=str(current_user.guid),
            # Per-profile state scope (see compute_app_id above): user-scoped
            # profiles share one /home/retro per user (single Steam login +
            # shared library); game-scoped profiles stay per-user-per-game.
            # Concurrent launches from different users never collide either way.
            app_id=app_id,
            docker_image=docker_image,
            runtime_profile=runtime_profile,
            app_env=app_env,
            app_mounts=app_mounts,
            keyboard_layout=keyboard_layout,
            mouse_speed=mouse_speed,
            media_id=str(media_item.guid),
        )
    except Exception as exc:
        logger.error("Lightrays launch failed: %s", exc)
        raise HTTPException(
            status_code=502,
            detail="Failed to start game streaming session — is Lightrays running?",
        ) from exc
    finally:
        # A recorded session replaces the placeholder. Also release on cancellation.
        await _safe_release_slot(str(current_user.guid), reservation)

    session_id = data["session_id"]

    # Surface the stream in viewing history so games appear in
    # recently-watched / continue-watching alongside other media.
    try:
        await ViewingHistoryService(db).create_or_update(
            user_guid=current_user.guid,
            media_item_guid=media_item.guid,
            progress_seconds=0.0,
        )
    except Exception as exc:
        logger.warning("Failed to write game stream history: %s", exc)

    await playback_changed()
    await queue_sync(str(current_user.guid))
    return LaunchResponse(
        session_id=session_id,
        websocket_url=data.get("websocket_url") or data.get("ws_url") or "",
        ws_ticket=data.get("ws_ticket") or "",
        ice_servers=await game_ice(
            str(current_user.guid),
            session_id,
            data.get("ice_servers", []),
            via_link=request.headers.get("x-streamarr-remote") == "1",
        ) or [],
    )


@router.get("/inactivity")
async def get_inactivity(session: DatabaseSession, current_user: CurrentSuperuser):
    return await _inactivity_settings(session)


@router.put("/inactivity")
async def update_inactivity(
    settings: InactivitySettings, session: DatabaseSession, current_user: CurrentSuperuser
):
    await SettingsService(session).set(_INACTIVITY_KEY, settings.model_dump())
    logger.info("Admin %s updated game inactivity alerts", current_user.guid)
    return settings


@router.get("/admin/sessions")
async def admin_game_sessions(
    session: DatabaseSession, current_user: CurrentSuperuser, response: Response
):
    response.headers["Cache-Control"] = "private, no-store"
    try:
        games = await monitored_sessions(str(current_user.guid))
    except Exception as exc:
        raise HTTPException(503, "Game monitoring unavailable") from exc
    if games:
        owners = {UUID(game["user_id"]) for game in games}
        users = await session.execute(
            select(User.guid, User.preferred_username, User.first_name, User.last_name)
            .where(User.guid.in_(owners))
        )
        names = {str(uid): login or f"{first} {last}".strip() for uid, login, first, last in users}
        for game in games:
            game["user_name"] = names.get(game["user_id"])
    return games


@router.get("/sessions")
async def active_sessions(
    session: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
    response: Response,
    previews: bool = False,
    live_preview: bool = False,
):
    response.headers["Cache-Control"] = "private, no-store"
    if not permissions or permissions.max_game_streams <= 0:
        return []
    owner = str(current_user.guid)
    cards = await session_cards(owner, session, previews)
    if live_preview and previews:
        # Active games may have fallen out of the limited continue-watching history.
        ids = [UUID(card["media_id"]) for card in cards if card.get("media_id")]
        years = {}
        if ids:
            dates = await session.execute(
                select(MediaItem.guid, MediaItem.release_date).where(
                    MediaItem.guid.in_(ids), MediaItem.media_type == MediaType.GAMES
                )
            )
            years = {str(guid): date.year for guid, date in dates if date}
        for card in cards:
            if year := years.get(card.get("media_id")):
                card["year"] = year
            # The preview endpoint uses a separate ticket namespace. Never
            # issue a playable session ticket to a library card.
            ticket = create_lightrays_token(
                owner, expires_minutes=1, scope="lightrays:ws",
                session_id=f"preview:{card['session_id']}",
            )
            if ticket:
                card["preview_ticket"] = ticket
    return cards



class CompanionMedia(BaseModel):
    playback_id: UUID | None = None
    encoder_session: str | None = Field(default=None, max_length=256)
    duration: float | None = Field(default=None, ge=0, le=604800)
    guid: UUID
    kind: Literal["episode", "movie", "song"]
    position: float = Field(ge=0, le=604800)
    paused: bool
    parked: bool = False
    show: str | None = Field(default=None, max_length=512)
    season: int | None = None
    episode: int | None = None
    game_volume: int | None = Field(default=None, ge=0, le=100)
    video_volume: int | None = Field(default=None, ge=0, le=100)
    music_volume: int | None = Field(default=None, ge=0, le=100)
    audio_language: str | None = Field(default=None, max_length=35)
    subtitle_language: str | None = Field(default=None, max_length=35)
    subtitles_off: bool | None = None


class GameDevice(BaseModel):
    # A fresh identifier for this player mount, independent of the login device.
    id: UUID
    kind: Literal["android", "desktop", "browser"]
    action: Literal["join", "pulse", "listen", "disconnect", "leave"] = "pulse"
    target: UUID | None = None


class SessionContext(SessionRequest):
    device: GameDevice | None = None
    resolution: str = Field(pattern=r"^([0-9]{1,5}[x×][0-9]{1,5})?$")
    fps: int = Field(ge=0, le=1000)
    ping: int = Field(ge=0, le=60000)
    loss: float = Field(ge=0, le=100)
    codec: str | None = Field(default=None, max_length=32)
    mbps: float | None = Field(default=None, ge=0, le=10000)
    media: CompanionMedia | None = None


@router.post("/sessions/context")
async def report_context(body: SessionContext, current_user: CurrentUser):
    record = await get_session_record(body.session_id)
    if not record or record["user_id"] != str(current_user.guid):
        raise HTTPException(status_code=404, detail="Session not found")
    values = body.model_dump(mode="json", exclude_unset=True, exclude={"session_id", "device"})
    device = body.device.model_dump(mode="json") if body.device else None
    media = values.get("media") or {}
    if encoder := media.pop("encoder_session", None):
        media["encoder_ref"] = playback_ref(encoder)
    state = await update_session_context(body.session_id, values, device)
    if body.device and body.device.action in {"join", "leave", "disconnect"}:
        await playback_changed()
    started_at = record.get("started_at")
    elapsed = max(0, time.time() - float(started_at)) if started_at else None
    return {"ok": True, "elapsed_seconds": elapsed, "devices": state}


@router.post("/reconnect")
async def reconnect(
    body: ReconnectRequest,
    request: Request,
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
):
    """Renew only the owner's WebSocket access, without allocating a new stream."""
    user_id = str(current_user.guid)
    extra = {}
    scope = "lightrays:ws"
    if body.mode != "reconnect":
        sessions, ice = await owned_sessions(user_id)
        session = next(
            (s for s in sessions if s["session_id"] == body.session_id), None
        )
        if not session or session["media_id"] != str(body.media_id):
            raise HTTPException(status_code=404, detail="Session not found")
        if session["devices"] >= 2 and not (body.resume and body.mode == "join"):
            raise HTTPException(status_code=409, detail="Two devices already connected")
        scope += f" lightrays:{body.mode}"
        extra = {
            "session_id": body.session_id,
            "ice_servers": ice,
            "websocket_url": session_websocket_url(body.session_id),
        }
        if body.width and body.height:
            extra["websocket_url"] += f"?fit_width={body.width}&fit_height={body.height}"
    record = await get_session_record(body.session_id)
    if not record or record.get("user_id") != user_id or not record.get("media_id"):
        raise HTTPException(status_code=404, detail="Session not found")
    if not permissions or permissions.max_game_streams <= 0:
        raise HTTPException(status_code=403, detail="Game streaming disabled")
    item = await MediaService(db).get_by_id(UUID(record["media_id"]))
    if not item or item.media_type != MediaType.GAMES:
        raise HTTPException(status_code=404, detail="Game not found")
    require_media_play_access(current_user, permissions, item)
    ticket = create_lightrays_token(
        user_id, expires_minutes=2, scope=scope, session_id=body.session_id
    )
    if not ticket:
        raise HTTPException(status_code=503, detail="Ticket signing unavailable")
    ice = await game_ice(
        user_id,
        body.session_id,
        extra.get("ice_servers"),
        via_link=request.headers.get("x-streamarr-remote") == "1",
    )
    if ice is not None:
        extra["ice_servers"] = ice
    return {"ws_ticket": ticket, **extra}


@router.post("/stop")
async def lightrays_stop(
    body: SessionRequest, db: DatabaseSession, current_user: CurrentUser
):
    return await _stop_game(body, db, current_user, end=False)


@router.post("/sessions/stop")
async def end_own_session(
    body: SessionRequest, db: DatabaseSession, current_user: CurrentUser
):
    """Notification actions are strictly owner-only, even for administrators."""
    return await _stop_game(body, db, current_user, end=True)


async def _check_session_access(session_id, current_user, *, end=False, admin_owner=None):
    if admin_owner is not None and not current_user.is_superuser:
        raise HTTPException(403, "Administrator required")
    try:
        record = await get_session_record(session_id)
    except Exception as exc:
        logger.warning("Failed to read lightrays session record: %s", exc)
        record = None
    # Fail closed: an unknown session (no Redis record) is treated as not
    # found rather than proxied to Lightrays, so ownership no longer depends
    # on Lightrays-side auth being active. Superusers may act on any session.
    if admin_owner is not None and record and record.get("user_id") != str(admin_owner):
        raise HTTPException(409, "Game owner changed")
    if (end and admin_owner is None) or not current_user.is_superuser:
        if record is None:
            raise HTTPException(status_code=404, detail="Session not found")
        if record.get("user_id") != str(current_user.guid):
            raise HTTPException(
                status_code=403, detail="Not authorized for this stream"
            )


async def _stop_game(body, db, current_user, *, end: bool, admin_owner: UUID | None = None):
    await _check_session_access(body.session_id, current_user, end=end, admin_owner=admin_owner)
    try:
        result = await stop_session(
            body.session_id,
            user_id=str(current_user.guid),
            admin=current_user.is_superuser and (not end or admin_owner is not None),
            **({"end": True} if end else {}),
        )
    except Exception as exc:
        logger.warning("Lightrays stop failed: %s", exc)
        raise HTTPException(
            status_code=502, detail="Failed to stop streaming session"
        ) from exc

    owner = admin_owner or current_user.guid
    await playback_changed()
    await queue_sync(str(owner))
    if result.get("status") == "detached":
        return result

    # Release the Redis tracking entry and capture the start time so we
    # can record final play duration in viewing history.
    meta = None
    try:
        meta = await release_session(body.session_id)
    except Exception as exc:
        logger.warning("Failed to release lightrays session: %s", exc)

    if meta and meta.get("media_id") and meta.get("started_at"):
        try:
            elapsed = max(0.0, time.time() - float(meta["started_at"]))
            from streamarr.modules.media.models.media import MediaItem as GameItem
            title = await db.scalar(select(GameItem.title).where(GameItem.guid==UUID(meta["media_id"])))
            db.add(history_entry(owner, title,"admin" if admin_owner else "game_ended", elapsed))
            await ViewingHistoryService(db).create_or_update(
                user_guid=owner,
                media_item_guid=UUID(meta["media_id"]),
                progress_seconds=elapsed,
            )
        except Exception as exc:
            logger.warning("Failed to update game stream history on stop: %s", exc)

    return result


@router.get("/stats/{session_id}")
async def lightrays_stats(session_id: str, current_user: CurrentUser):
    """Proxy container stats from Lightrays."""
    await _check_session_access(session_id, current_user)
    try:
        return await get_stats(
            session_id,
            user_id=str(current_user.guid),
            admin=current_user.is_superuser,
        )
    except Exception as exc:
        logger.warning("Lightrays stats failed: %s", exc)
        raise HTTPException(
            status_code=502, detail="Failed to get session stats"
        ) from exc


@router.get("/platforms/{media_id}", response_model=list[GamePlatform])
async def lightrays_platforms(
    media_id: UUID, db: DatabaseSession, current_user: CurrentUser
):
    """List the platforms a game can be played on (for the player's picker).

    Each entry says whether that platform is already downloaded and whether a
    release is available to acquire, so the UI can offer "Play" vs "Download".
    """
    media_service = MediaService(db)
    media_item = await media_service.get_by_id(media_id)
    if not media_item or media_item.media_type != MediaType.GAMES:
        raise HTTPException(status_code=404, detail="Game not found")
    plats = await available_platforms(db, media_item)
    return [GamePlatform(**p) for p in plats]


# ── Steam library link / import ──────────────────────────────────────────────


@router.post("/steam/import", response_model=SteamImportResponse)
async def lightrays_steam_import(
    db: DatabaseSession,
    current_user: CurrentUser,
):
    """Import the current user's Steam library into GAMES media items.

    Reads the on-disk Steam state a launched Steam session persisted (the
    user-scoped ``<user_guid>-steam`` app dir mounted read-only from the
    Lightrays state dir), then upserts each owned/installed app as a game.

    Scoped to the authenticated user's own Steam state — a superuser importing
    their own library is fine, but there is no cross-user import path. Degrades
    gracefully: a missing dir, an empty library or a read/parse error surfaces
    as a clear 4xx (never a 500) so the UI can prompt the user to launch and
    log into Steam first.
    """
    steam_dir = _user_steam_state_dir(str(current_user.guid))
    if not _steam_dir_exists(steam_dir):
        raise HTTPException(
            status_code=409,
            detail="No Steam data found — launch and log into Steam first.",
        )

    try:
        games = read_steam_library(steam_dir)
    except Exception as exc:  # noqa: BLE001 — defensive: never surface a 500
        logger.warning(
            "Failed to read Steam library for user %s: %s", current_user.guid, exc
        )
        raise HTTPException(
            status_code=400,
            detail="Could not read Steam library — the data may be incomplete "
            "or corrupt.",
        ) from exc

    if not games:
        raise HTTPException(
            status_code=409,
            detail="No Steam games found — launch and log into Steam first.",
        )

    result = await import_steam_games(db, games)
    return SteamImportResponse(
        created=int(result.get("created", 0)),
        updated=int(result.get("updated", 0)),
        skipped=int(result.get("skipped", 0)),
        read=len(games),
        items=list(result.get("items", [])),
    )


@router.get("/steam/status", response_model=SteamStatusResponse)
async def lightrays_steam_status(current_user: CurrentUser):
    """Report whether the user's Steam state is linked and how many games read.

    Lets the UI show a "linked / N games" indicator without mutating anything.
    Never raises on a missing dir or a read error — reports ``linked=False`` /
    ``games=0`` instead.
    """
    steam_dir = _user_steam_state_dir(str(current_user.guid))
    if not _steam_dir_exists(steam_dir):
        return SteamStatusResponse(linked=False, games=0)
    try:
        games = read_steam_library(steam_dir)
    except Exception as exc:  # noqa: BLE001 — status must never 500
        logger.warning(
            "Failed to read Steam library for user %s: %s", current_user.guid, exc
        )
        return SteamStatusResponse(linked=True, games=0)
    return SteamStatusResponse(linked=True, games=len(games))
