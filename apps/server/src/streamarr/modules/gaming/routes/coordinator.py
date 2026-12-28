"""Coordinator cloud-gaming API — launch / stop / stats for game streaming sessions."""

import asyncio
import logging
import re
import time
from typing import Any, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from jose import JWTError, jwt
from pydantic import BaseModel, Field, StrictBool
from sqlalchemy import select

from streamarr.api.clients import GameCloser, GameViewer, check_command, limited
from streamarr.api.dependencies import (
    CurrentSuperuser,
    CurrentUser,
    DatabaseSession,
    UserPermissionsDep,
)
from streamarr.api.rate_limit import join_rate_limit, rate_limit
from streamarr.infrastructure.messaging.broker import worker_task
from streamarr.integrations.steam.importer import import_steam_games
from streamarr.modules.admin.services.admin_playbacks import (
    playback_ref,
)
from streamarr.modules.artwork.models.overlay import OverlayMediaScope
from streamarr.modules.artwork.overlays.badges import enabled_badges
from streamarr.modules.computing.services import runners
from streamarr.modules.computing.services.credentials import COORDINATOR_JWT_AUDIENCE
from streamarr.modules.gaming.routes.game_push import router as push_router
from streamarr.modules.gaming.services import (
    couch,
    game_saves,
    launchers,
    roms,
    runner_packages,
    session_control,
    store_libraries,
)
from streamarr.modules.gaming.services.container_profiles import (
    EmulatorSetupError,
    available_platforms,
    compute_app_id,
    configured_game_start,
    game_profile_platform,
    permitted_game,
    resolve_launch_config,
    valid_image_reference,
)
from streamarr.modules.gaming.services.coordinator import (
    ProfileInUse,
    get_session_record,
    get_stats,
    launch_session,
    owned_sessions,
    preview_ticket,
    release_session_slot,
    reserve_session_slot,
    session_host,
    session_websocket_url,
    update_session_context,
)
from streamarr.modules.gaming.services.game_offerings import (
    offered_platforms,
    platform_allowed,
)
from streamarr.modules.gaming.services.game_push import (
    INACTIVITY_KEY as _INACTIVITY_KEY,
)
from streamarr.modules.gaming.services.game_push import InactivitySettings
from streamarr.modules.gaming.services.game_push import (
    inactivity_settings as _inactivity_settings,
)
from streamarr.modules.gaming.services.installs import access as installations
from streamarr.modules.gaming.services.session_control import (
    check_session_access,
    stop_game,
)
from streamarr.modules.gaming.services.session_updates import personal_session_cards
from streamarr.modules.integrations.services import games as personal_games
from streamarr.modules.link.services.cloud import game_ice
from streamarr.modules.media.models.media import MediaItem, MediaType
from streamarr.modules.media.services.media import MediaService
from streamarr.modules.media.services.media_access import (
    require_game_stream_access,
    require_library_time,
    require_media_play_access,
)
from streamarr.modules.playback.schemas.activity import PlaybackSample
from streamarr.modules.settings.services.store import SettingsService
from streamarr.modules.watchparty.services import games as party_games

logger = logging.getLogger(__name__)

router = APIRouter()
router.include_router(push_router)

# ── Request / Response schemas ──────────────────────────────────────────────


class LaunchRequest(BaseModel):
    access_request: UUID | None = None
    party_id: UUID | None = None
    couch: Literal["host", "guest"] | None = None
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


class RomSelection(BaseModel):
    file_guid: UUID


class RomOption(RomSelection):
    name: str
    selected: bool


class GamePlatform(BaseModel):
    platform: str
    label: str
    runtime: str
    downloaded: bool
    release_available: bool
    can_launch: bool
    experimental: bool = False
    roms: list[RomOption] = Field(default_factory=list)


class LaunchResponse(BaseModel):
    party_shared: bool | None = None
    session_id: str
    websocket_url: str
    ws_ticket: str = ""
    ice_servers: list[dict[str, Any]] = []


class SessionRequest(BaseModel):
    session_id: str


class EndSessionRequest(SessionRequest):
    confirmed: StrictBool = False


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


def _validate_coordinator_docker_image(value: Any) -> str | None:
    if value is None:
        return None
    image = str(value).strip()
    if not image:
        return None
    if not valid_image_reference(image):
        raise HTTPException(status_code=400, detail="Invalid Coordinator Docker image")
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
        logger.warning("Failed to release coordinator reservation slot: %s", exc)


def _require_signal_access(
    claims: dict[str, Any], sid: str, channel: str | None, owner: str
) -> None:
    """Bind the signed ticket to exactly one session, channel and kind of peer."""
    expected = f"{channel[1:]}:{sid}" if channel else sid
    scope = str(claims.get("scope", ""))
    scopes = scope.split()
    if claims.get("sid") != expected or "coordinator:ws" not in scopes:
        raise HTTPException(403)

    # The runner consumes the opaque seat or lobby ID. It never authorizes
    # a preview, a takeover, or any other session.
    if channel == "/pad" or {"coordinator:pad", "coordinator:ask"}.intersection(scopes):
        if channel != "/pad" or scope not in (couch.PAD_SCOPE, couch.ASK_SCOPE):
            raise HTTPException(403)
    elif "coordinator:guest" in scopes:
        if channel or scope != party_games.GUEST_SCOPE:
            raise HTTPException(403)
    else:
        if claims.get("sub") != owner:
            raise HTTPException(403)
        return
    UUID(str(claims.get("sub", "")))


# ── Endpoints ───────────────────────────────────────────────────────────────


@router.get("/signal-target", include_in_schema=False)
async def signal_target(request: Request):
    """Internal nginx auth subrequest. Route only signed, session-bound tickets."""
    path = request.headers.get("x-streamarr-signal-path", "").split("?", 1)[0]
    match = re.fullmatch(r"/api/coordinator-ws/([0-9a-f]{16})(/preview|/pad)?", path)
    bearer = request.headers.get("authorization", "")
    ticket = (
        bearer[7:]
        if bearer.startswith("Bearer ")
        else next(
            (
                v.strip()
                for v in request.headers.get("sec-websocket-protocol", "").split(",")
                if v.strip() not in ("", "coordinator")
            ),
            "",
        )
    )
    if not match or not ticket or len(ticket) > 4096:
        raise HTTPException(403)
    sid = match[1]
    record = await get_session_record(sid)
    if not record or not record.get("user_id"):
        raise HTTPException(403)
    try:
        node = await session_host(sid, record)
        if not node.secret:
            raise HTTPException(403)
        claims = jwt.decode(
            ticket,
            node.secret,
            algorithms=["HS256"],
            audience=COORDINATOR_JWT_AUDIENCE,
            options={"require_exp": True, "require_aud": True, "require_sub": True},
        )
        _require_signal_access(claims, sid, match[2], record["user_id"])
        if match[2] == "/preview" and request.headers.get("x-streamarr-remote") == "1":
            options = claims.get("preview")
            if not isinstance(options, dict) or options.get("via_link") is not True:
                raise HTTPException(403)
        origin = await runners.proxy_origin(node)
    except (JWTError, ValueError, runners.Unavailable):
        raise HTTPException(403) from None
    return Response(
        status_code=204,
        headers={"X-Streamarr-Runner": origin, "Cache-Control": "no-store"},
    )


@router.get("/launchers")
async def game_launchers(
    response: Response,
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
):
    """Show the catalogue to eligible users, including personal installations."""
    response.headers["Cache-Control"] = "private, no-store"
    return await launchers.catalog(db, current_user, permissions)


async def _game_target(db, media_id, current_user, permissions, *, session_id=None):
    launcher = launchers.identify(media_id)
    if launcher:
        require_library_time(permissions, MediaType.GAMES)
        return await launchers.resolve(
            db, current_user, permissions, launcher, UUID(str(media_id))
        )
    item = await MediaService(db).get_by_id(media_id)
    if not item:
        raise HTTPException(404, "Media not found")
    if item.media_type != MediaType.GAMES:
        raise HTTPException(400, "Coordinator streaming is only available for games")
    if session_id and getattr(permissions, "request_access", False):
        from streamarr.modules.acquisition.services.stream_grants import (
            for_stream,
            game_ref,
        )

        permissions = await for_stream(
            db, current_user, permissions, item, game_ref(session_id)
        )
    require_media_play_access(current_user, permissions, item)
    if not await permitted_game(db, item, permissions):
        raise HTTPException(403, "No permitted platform for this game.")
    return item, None


@router.post("/preflight/{media_id}")
async def game_preflight(
    media_id: UUID,
    request: Request,
    response: Response,
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
    access_request: UUID | None = None,
):
    """Check remote gaming access and ICE before allocating a GPU session."""
    if access_request:
        from streamarr.modules.acquisition.services.stream_grants import before_start

        permissions = await before_start(
            db, current_user, permissions, media_id, access_request, game=True
        )
    response.headers["Cache-Control"] = "private, no-store"
    if (
        getattr(permissions, "game_platforms", None) is None
        and request.headers.get("x-streamarr-remote") != "1"
        and not launchers.identify(media_id)
    ):
        return {"ice_servers": []}
    require_game_stream_access(permissions)
    await _game_target(db, media_id, current_user, permissions)
    if request.headers.get("x-streamarr-remote") != "1":
        return {"ice_servers": []}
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


async def _request_rom(db, media_item, current_user, platform, permissions):
    """Only acknowledge a pending start after a real transfer has been claimed."""
    from streamarr.modules.playback.services.play import request_game_download

    if not platform:
        choices = [
            p["platform"]
            for p in await available_platforms(db, media_item, permissions)
            if p["can_launch"] and p["release_available"] and not p["downloaded"]
        ]
        if len(choices) == 1:
            platform = choices[0]
    action = await request_game_download(
        db, media_item, current_user.guid, platform, permissions=permissions
    )
    code = {"downloading": 409, "searching": 425, "request": 403, "error": 429}
    raise HTTPException(code.get(action.status, 422), action.message)


async def _reserve_game_slot(
    user_id: str, max_game_streams: int, app_id: str, media_id: str
) -> str:
    # Atomically reserve a concurrency slot. ``None`` means the user is
    # already at the cap. The reservation counts toward the cap until the
    # real session record replaces it, closing the count→check→launch race.
    async def reserve():
        return await reserve_session_slot(
            user_id, max_game_streams, app_id=app_id, media_id=media_id
        )

    try:
        reservation = await reserve()
    except ProfileInUse:
        reservation = None
    if reservation is None:
        try:
            await owned_sessions(user_id)
        except Exception:
            logger.warning("Cannot reconcile game slots", exc_info=True)
        reservation = await reserve()
    if reservation is None:
        raise HTTPException(
            status_code=429,
            detail=f"Maximum concurrent game streams reached ({max_game_streams}). Stop another session first.",
        )
    return reservation


async def _preferred_rom(db, user, permissions, media_id, platform):
    preferred = roms.preferred_id(user, media_id)
    if not preferred:
        return None
    for option in await roms.choices(db, user, permissions, media_id):
        if str(option.guid) == preferred:
            # Keep the preference if its system is temporarily unavailable, but
            # let the resolver choose another enabled file for this launch.
            if option.platform not in await offered_platforms(db, permissions):
                return None
            return option if not platform or platform == option.platform else None
    raise HTTPException(
        422, "The selected ROM is unavailable. Choose a version on the game page."
    )


async def _launch_target(
    db, media_id: UUID, body: LaunchRequest, current_user, permissions, *, invited=False
):
    game, launcher = await _game_target(db, media_id, current_user, permissions)
    limit = require_game_stream_access(permissions)
    if body.platform is not None and body.platform not in await offered_platforms(
        db, permissions
    ):
        raise HTTPException(403, "This platform is disabled in the Games library.")
    if body.platform is not None and (launcher or configured_game_start(game)):
        raise HTTPException(400, "A configured game has no platform selection")
    if launcher and (body.party_id or body.couch):
        raise HTTPException(400, "A launcher cannot be shared")
    if body.couch or body.controllers > 1 or body.party_id:
        from streamarr.modules.watchparty.services.access import require_party

        require_party(permissions, create=not (body.party_id or invited), control=True)
    if body.couch and (body.party_id or body.controllers != 1):
        raise HTTPException(400, "Each local screen uses one independent controller")
    if body.party_id:
        room = await party_games.host_room(db, body.party_id, current_user.guid)
        body.controllers = 1 if room.game_mode == "single" else 4
    rom = (
        None
        if launcher
        else await _preferred_rom(
            db, current_user, permissions, media_id, body.platform
        )
    )
    try:
        config = await resolve_launch_config(
            db,
            game,
            rom.platform if rom else body.platform,
            launcher_profile=launcher,
            selected_rom=rom,
            permissions=permissions,
        )
        if rom:
            # Regional titles keep the per-user save directory they used before grouping.
            config["save_game_guid"] = rom.owner
    except EmulatorSetupError as exc:
        raise HTTPException(422, str(exc)) from exc
    if not launcher:
        await installations.configure(
            db, game, config, current_user, permissions, guest=body.couch == "guest"
        )
    await _check_game_offering(db, config, game, body, current_user, permissions)
    return game, launcher, config, limit


def _game_home(current_user, media_item, launcher_profile, launch_config):
    # Derive the persistent-state key (mounted as /home/retro). A "user"-scoped
    # profile (e.g. steam) shares ONE state per user across all of that user's
    # games — a single Steam login + one shared library — while a "game"-scoped
    # profile keeps the legacy per-user-per-game isolation.
    return compute_app_id(
        user_guid=str(current_user.guid),
        game_guid=str(
            launchers.BY_KEY[launcher_profile.launcher].guid
            if launcher_profile
            else launch_config.get("save_game_guid", media_item.guid)
        ),
        state_scope=launch_config.get("state_scope") or "game",
        profile_name=launch_config.get("profile_name"),
    )


@router.post(
    "/saves/{media_id}",
    dependencies=[
        Depends(rate_limit(max_calls=20, window_seconds=60, scope="game-saves"))
    ],
)
async def player_saves(
    media_id: UUID,
    body: game_saves.Command,
    response: Response,
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
):
    """Use exactly the game, store, permissions and home used by Play."""
    response.headers["Cache-Control"] = "private, no-store"
    game, launcher, config, _ = await _launch_target(
        db, media_id, LaunchRequest(), current_user, permissions
    )
    if launcher and media_id == launchers.BY_KEY[launcher.launcher].guid:
        raise HTTPException(422, "Select a game, not a launcher")
    app = _game_home(current_user, game, launcher, config)
    return await game_saves.request(
        db,
        str(current_user.guid),
        str(game.guid),
        app,
        game_saves.target(game, config),
        body,
        host=config.get("build_host"),
    )


async def _check_game_offering(db, config, game, body, user, permissions):
    """The resolved file and store decide the policy, including implicit starts."""
    allowed = await offered_platforms(db, permissions)
    platform = config.get("platform") or body.platform
    profile = config.get("launcher_binding")
    if profile is not None:
        if not profile.available or not await launchers.permitted(
            db, user, permissions
        ):
            raise HTTPException(403, "Launcher unavailable")
        if body.couch == "guest":
            raise HTTPException(
                403, "A temporary player cannot use a personal launcher."
            )
    if not platform:
        if not configured_game_start(game) and config.get("profile_name") == "retro":
            # A missing ROM can still initiate a download, which is independently scoped.
            return
        platform = game_profile_platform(game)
    if platform not in allowed:
        raise HTTPException(403, "This platform is disabled in the Games library.")
    config["platform"] = platform


async def _launch_environment(
    db, media_item, launcher_profile, launch_config, current_user, platform, permissions
):
    """Check the selected payload before merging per-user controller overrides."""
    # A verified installation uses its tested profile, including when a
    # player has also customized RetroArch or connected a separate launcher.
    if launch_config.get("build"):
        return launch_config["app_env"]
    app_env = launchers.launch_environment(
        launch_config.get("app_env"),
        launch_config.get("launcher_binding") or launcher_profile,
    )

    if (
        launcher_profile
        and media_item.guid == launchers.BY_KEY[launcher_profile.launcher].guid
    ):
        app_env = {
            **(app_env or {}),
            **await store_libraries.launcher_export(
                db, current_user.guid, launcher_profile
            ),
        }

    if launcher_profile is None and not configured_game_start(media_item):
        env = app_env or {}
        if launch_config.get("profile_name") == "retro" and not env.get("RETRO_ROM"):
            await _request_rom(db, media_item, current_user, platform, permissions)
        if not (env.get("RETRO_ROM") or env.get("STREAMARR_GAME_FILE")):
            # An IGDB hit or a downloaded installer must never open the default
            # store desktop, let alone execute a newly downloaded program.
            raise HTTPException(422, "Configure the game or emulator before launching.")
    # Per-user controller settings (retro container reads RETRO_* to build a
    # RetroArch input override). Harmless to non-retro images, which ignore them.
    controller_env = _controller_env(current_user.gaming_preferences or {})
    if controller_env:
        app_env = {**(app_env or {}), **controller_env}
    return app_env


@router.post("/launch/{media_id}", response_model=LaunchResponse)
async def coordinator_launch(
    media_id: UUID,
    body: LaunchRequest,
    request: Request,
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
):
    """Start a game or a published launcher through the same session service."""
    from streamarr.modules.acquisition.services import stream_grants

    if body.access_request and (body.party_id or body.couch or body.controllers > 1):
        raise HTTPException(403, "A single stream approval is for one player")
    try:
        async with stream_grants.admission(
            db, current_user, permissions, media_id, body.access_request, game=True
        ) as ticket:
            launched = await _start_game(
                media_id, body, request, db, current_user, ticket.permissions
            )
            if body.access_request and getattr(launched, "session_id", None):
                await ticket.bind(
                    db, stream_grants.game_ref(launched.session_id), launched.session_id
                )
            return launched
    except runner_packages.Preparing as pending:
        return pending.response()


async def _start_game(
    media_id,
    body: LaunchRequest,
    request,
    db,
    current_user,
    permissions,
    *,
    invited=False,
) -> LaunchResponse:
    # The actual count and slot reservation are atomic just before launch.
    (
        media_item,
        launcher_profile,
        launch_config,
        max_game_streams,
    ) = await _launch_target(
        db, media_id, body, current_user, permissions, invited=invited
    )
    gaming_prefs = current_user.gaming_preferences or {}
    keyboard_layout, mouse_speed = _input_preferences(gaming_prefs)

    docker_image = _validate_coordinator_docker_image(launch_config.get("docker_image"))
    runtime_profile = launch_config.get("runtime_profile")
    app_env = await _launch_environment(
        db,
        media_item,
        launcher_profile,
        launch_config,
        current_user,
        body.platform,
        permissions,
    )
    app_env = await runner_packages.prepare(launch_config, app_env)
    # Sanctioned host→container bind mounts merged from the container profile +
    # per-game config. Already normalised/validated to {host,container,ro} by
    # resolve_launch_config; Coordinator enforces the host-path allowlist.
    app_mounts = launch_config.get("app_mounts") or None

    app_id = _game_home(current_user, media_item, launcher_profile, launch_config)

    if body.couch == "guest":
        app_id = f"guest:{uuid4().hex}"

    reservation = None
    seat = None
    try:
        reservation = await _reserve_game_slot(
            str(current_user.guid), max_game_streams, app_id, str(media_item.guid)
        )
        # Passing ``media_id`` makes launch + Redis bookkeeping atomic inside
        # launch_session: it records the session and rolls the Coordinator
        # launch back if recording fails, so no orphaned GPU session is left
        # behind. This is the single record_session path.
        seat, managed = await installations.reserve(
            db,
            media_item,
            launch_config.get("build"),
            current_user,
            permissions,
            guest=body.couch == "guest",
        )
        data = await launch_session(
            **managed,
            title=media_item.title or "Game",
            width=body.width,
            height=body.height,
            fps=body.fps,
            bitrate_kbps=body.bitrate_kbps,
            controllers=body.controllers,
            fresh=bool(managed or body.couch or body.party_id or body.controllers > 1),
            couch=bool(body.couch or (body.controllers > 1 and not body.party_id)),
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
            platform=launch_config.get("platform"),
        )
        await installations.attach(db, seat, data["session_id"])
    except ProfileInUse:
        await installations.drop_reservation(db, seat)
        raise HTTPException(
            423,
            "This profile is already in use. Resume or end the active session first.",
        ) from None
    except HTTPException:
        raise
    except runners.Unavailable:
        await installations.drop_reservation(db, seat)
        raise HTTPException(503, "No available host for game streaming") from None
    except Exception as exc:
        # A lost response does not imply the game stopped. Keep the durable
        # seat until the runtime inventory confirms the outcome, even on cancellation.
        logger.error("Coordinator launch failed: %s", type(exc).__name__)
        raise HTTPException(
            status_code=502,
            detail="Failed to start game streaming session — is Coordinator running?",
        ) from exc
    finally:
        # A recorded session replaces the placeholder. Also release on cancellation.
        if reservation:
            await _safe_release_slot(str(current_user.guid), reservation)

    session_id = data["session_id"]
    owner, game_id = current_user.guid, media_item.guid
    shared = None
    if body.party_id:
        shared = await party_games.publish(
            db,
            body.party_id,
            owner,
            media_item,
            session_id,
            platform=launch_config.get("platform"),
        )
    await store_libraries.remember_host(db, owner, app_env, data.get("profile_host"))
    await session_control.record_game_start(db, session_id, owner, game_id)
    return LaunchResponse(
        party_shared=shared,
        session_id=session_id,
        websocket_url=data.get("websocket_url") or data.get("ws_url") or "",
        ws_ticket=data.get("ws_ticket") or "",
        ice_servers=await game_ice(
            str(owner),
            session_id,
            data.get("ice_servers", []),
            via_link=request.headers.get("x-streamarr-remote") == "1",
        )
        or [],
    )


@router.post(
    "/couch/create",
    dependencies=[
        Depends(rate_limit(max_calls=20, window_seconds=60, scope="couch-screen"))
    ],
)
async def create_screen(
    body: couch.ScreenRequest,
    response: Response,
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
):
    """Offer one local screen for a specific game for three minutes."""
    response.headers["Cache-Control"] = "private, no-store"
    return await couch.create(db, body, current_user, permissions)


@router.post("/couch/preview", dependencies=[Depends(join_rate_limit)])
async def preview_screen(
    body: couch.Lookup,
    response: Response,
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
):
    response.headers["Cache-Control"] = "private, no-store"
    return await couch.preview(db, body, current_user, permissions)


@router.post("/couch/approve", dependencies=[Depends(join_rate_limit)])
async def approve_screen(
    body: couch.Pairing,
    request: Request,
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
):
    """Consent on the player's device. Never return an owner ticket to the display."""
    grant, permissions = await couch.reserve(db, body, current_user, permissions)
    launched = None
    try:
        launched = await _start_game(
            grant.media_id,
            LaunchRequest(couch="host", width=1280, height=720, bitrate_kbps=6000),
            request,
            db,
            current_user,
            permissions,
            invited=True,
        )
        await couch.attach(body, grant, launched.session_id)
    except runner_packages.Preparing as pending:
        await couch.release_reservation(body, grant)
        return pending.response()
    except (Exception, asyncio.CancelledError):
        # Never terminate an existing profile. Only roll back the fresh launch
        # made here if the screen closed or attaching it failed.
        try:
            if launched:
                await stop_game(launched.session_id, db, current_user, end=True)
        finally:
            await couch.cancel(body, grant)
        raise
    return {"status": "approved"}


@router.post("/couch/controller")
async def couch_controller(
    body: couch.Controller,
    response: Response,
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
):
    response.headers["Cache-Control"] = "private, no-store"
    return await couch.controller(db, body, current_user, permissions)


@router.post("/couch/display")
async def shared_screen(
    body: couch.Display,
    request: Request,
    response: Response,
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
):
    response.headers["Cache-Control"] = "private, no-store"
    return await couch.display(
        db,
        body,
        current_user,
        permissions,
        via_link=request.headers.get("x-streamarr-remote") == "1",
    )


@router.get("/inactivity")
async def get_inactivity(session: DatabaseSession, current_user: CurrentSuperuser):
    return await _inactivity_settings(session)


@router.put("/inactivity")
async def update_inactivity(
    settings: InactivitySettings,
    session: DatabaseSession,
    current_user: CurrentSuperuser,
):
    await SettingsService(session).set(_INACTIVITY_KEY, settings.model_dump())
    logger.info("Admin %s updated game inactivity alerts", current_user.guid)
    return settings


@router.get("/admin/sessions")
async def admin_game_sessions(
    session: DatabaseSession, current_user: CurrentSuperuser, response: Response
):
    response.headers["Cache-Control"] = "private, no-store"
    return await session_control.admin_game_sessions(session, current_user)


@router.get("/sessions")
async def active_sessions(
    request: Request,
    session: DatabaseSession,
    caller: GameViewer,
    response: Response,
    previews: bool = False,
    live_preview: bool = False,
):
    response.headers["Cache-Control"] = "private, no-store"
    if caller.client:
        owned = await personal_games.owned_games(caller.client)
        return limited(
            [
                {
                    "session_id": row["session_id"],
                    "media_id": row["media_guid"],
                    "title": row["title"],
                    "devices": row["connected_devices"],
                    "context": {"resolution": row["resolution"]},
                    "input_idle_seconds": row["idle_seconds"],
                }
                for row in owned.values()
            ]
        )
    current_user = caller.user
    permissions = await caller.permissions(session)
    owner = str(current_user.guid)
    if not previews:
        return await personal_session_cards(current_user, permissions, session)
    enabled = await enabled_badges(session, continue_card=True)
    policy = enabled.previews.get(OverlayMediaScope.GAME)
    link = request.headers.get("x-streamarr-remote") == "1"
    # The Android notification can request a still. WebSocket readers only need
    # a ticket. Polling for a ticket must never capture a compositor frame.
    snapshots = bool(
        not live_preview and policy and policy.mode("card", link=link) != "off"
    )
    cards = await personal_session_cards(current_user, permissions, session, snapshots)
    if live_preview:
        await _game_card_details(session, cards, enabled[OverlayMediaScope.GAME])
    for card in cards:
        parked = card.get("parked", card.get("devices") == 0)
        if not policy or policy.mode("card", link=link, parked=parked) == "off":
            card.pop("preview", None)
        if not live_preview or not policy:
            continue
        views = policy.views(link=link, parked=parked)
        if set(views.values()) == {"off"}:
            continue
        ticket = await preview_ticket(
            owner, card["session_id"], policy.game_limits(link=link)
        )
        if ticket:
            card["preview_ticket"] = ticket
            card["preview_views"] = views
    return cards


async def _game_card_details(session, cards, fields):
    # Active games may have fallen out of the limited continue-watching history.
    ids = [UUID(card["media_id"]) for card in cards if card.get("media_id")]
    if not ids:
        return
    rows = await session.execute(
        select(
            MediaItem.guid,
            MediaItem.release_date,
            MediaItem.backdrop_path,
            MediaItem.poster_path,
        ).where(MediaItem.guid.in_(ids), MediaItem.media_type == MediaType.GAMES)
    )
    details = {str(row.guid): row for row in rows}
    for card in cards:
        if game := details.get(card.get("media_id")):
            if "year" in fields and game.release_date:
                card["year"] = game.release_date.year
            if cover := game.backdrop_path or game.poster_path:
                card["artwork"] = cover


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
    telemetry: PlaybackSample | None = None
    device: GameDevice | None = None
    resolution: str = Field(pattern=r"^([0-9]{1,5}[x×][0-9]{1,5})?$")
    fps: int = Field(ge=0, le=1000)
    ping: int = Field(ge=0, le=60000)
    loss: float = Field(ge=0, le=100)
    codec: str | None = Field(default=None, max_length=32)
    mbps: float | None = Field(default=None, ge=0, le=10000)
    media: CompanionMedia | None = None


def _game_sample(body: SessionContext, state: dict | None) -> PlaybackSample | None:
    # A second device mirroring a game must not count the same seconds twice.
    owner = (state or {}).get("owner")
    if body.device and owner and owner != str(body.device.id):
        return None
    sample = body.telemetry or PlaybackSample()
    # Signalling can use Link while the actual WebRTC media flows directly.
    return PlaybackSample(
        method="game",
        client=body.device.kind if body.device else sample.client,
        display_resolution=sample.display_resolution,
        stream_resolution=body.resolution,
        video_codec=body.codec,
        audio_codec=sample.audio_codec,
        network=sample.network,
        connection=sample.connection
        if sample.connection in {"direct", "turn"}
        else None,
    )


@router.post("/sessions/context")
async def report_context(
    body: SessionContext, current_user: CurrentUser, db: DatabaseSession
):
    record = await get_session_record(body.session_id)
    if not record or record["user_id"] != str(current_user.guid):
        raise HTTPException(status_code=404, detail="Session not found")
    values = body.model_dump(
        mode="json", exclude_unset=True, exclude={"session_id", "device", "telemetry"}
    )
    device = body.device.model_dump(mode="json") if body.device else None
    media = values.get("media") or {}
    if encoder := media.pop("encoder_session", None):
        media["encoder_ref"] = playback_ref(encoder)
    state = await update_session_context(body.session_id, values, device)
    if body.device and body.device.action in {"join", "leave", "disconnect"}:
        await session_control.session_changed(current_user.guid)
    started_at = record.get("started_at")
    elapsed = max(0, time.time() - float(started_at)) if started_at else None
    if elapsed and record.get("media_id"):
        await session_control.checkpoint_game(
            db,
            body.session_id,
            record,
            int(elapsed),
            leaving=bool(body.device and body.device.action == "leave"),
            joining=bool(body.device and body.device.action == "join"),
            telemetry=_game_sample(body, state),
        )
    return {"ok": True, "elapsed_seconds": elapsed, "devices": state}


async def _join_servers(body: ReconnectRequest, user_id: str) -> list[dict]:
    sessions, ice = await owned_sessions(user_id)
    session = next((s for s in sessions if s["session_id"] == body.session_id), None)
    if not session or session["media_id"] != str(body.media_id):
        raise HTTPException(status_code=404, detail="Session not found")
    if session["devices"] >= 2 and not (body.resume and body.mode == "join"):
        raise HTTPException(status_code=409, detail="Two devices already connected")
    return ice


async def _reconnect_record(
    body: ReconnectRequest, user_id: str, permissions: UserPermissionsDep
):
    """Check session identity and its actual platform before contacting the runner."""
    record = await get_session_record(body.session_id)
    if not record or not record.get("user_id") or not record.get("media_id"):
        raise HTTPException(status_code=404, detail="Session not found")
    owner = record["user_id"]
    guest = owner != user_id
    if guest and (
        body.mode == "takeover"
        or (body.mode == "join" or body.media_id)
        and str(body.media_id) != record["media_id"]
    ):
        raise HTTPException(404, "Session not found")
    require_game_stream_access(permissions)
    if not platform_allowed(permissions, record.get("platform")):
        raise HTTPException(403, "Game platform unavailable")
    return record


@router.post("/reconnect")
async def reconnect(
    body: ReconnectRequest,
    request: Request,
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
):
    """Attach the owner or one eligible member of an explicitly shared game."""
    user_id = str(current_user.guid)
    record = await _reconnect_record(body, user_id, permissions)
    owner = record["user_id"]
    guest = owner != user_id
    ice = None
    extra: dict[str, Any] = {}
    try:
        node = await session_host(body.session_id, record)
        if guest:
            # Recheck current library, age and membership before granting video.
            extra = await party_games.watch(
                db, body.session_id, current_user.guid, record, node
            )
        else:
            scope = "coordinator:ws"
            if body.mode != "reconnect":
                ice = await _join_servers(body, user_id)
                scope += f" coordinator:{body.mode}"
            await _game_target(
                db,
                UUID(record["media_id"]),
                current_user,
                permissions,
                session_id=body.session_id,
            )
            await installations.check_member(db, body.session_id, current_user.guid)
            extra["ws_ticket"] = node.token(user_id, scope, session_id=body.session_id)
    except runners.Unavailable:
        raise HTTPException(503, "Game runner unavailable") from None
    if body.mode != "reconnect":
        url = session_websocket_url(body.session_id, node.id)
        if not guest and body.width and body.height:
            url += f"?fit_width={body.width}&fit_height={body.height}"
        extra.update(session_id=body.session_id, websocket_url=url)
    if not extra.get("ws_ticket"):
        raise HTTPException(status_code=503, detail="Ticket signing unavailable")
    ice = await game_ice(
        owner,
        body.session_id,
        ice if node.id == runners.PRIMARY else None,
        via_link=request.headers.get("x-streamarr-remote") == "1",
    )
    if ice is not None:
        extra["ice_servers"] = ice
    return extra


@router.post("/stop")
async def coordinator_stop(
    body: SessionRequest, db: DatabaseSession, current_user: CurrentUser
):
    return await stop_game(body.session_id, db, current_user, end=False)


@router.post("/sessions/stop")
async def end_own_session(
    body: EndSessionRequest, db: DatabaseSession, caller: GameCloser, request: Request
):
    """Notification actions are strictly owner-only, even for administrators."""
    if caller.client:
        await check_command(request, caller.client, end=True)
        if not body.confirmed:
            raise HTTPException(400, "Confirm ending the selected game")
        return limited(await personal_games.end_game(caller.client, body.session_id))
    return await stop_game(body.session_id, db, caller.user, end=True)


@router.get("/stats/{session_id}")
async def coordinator_stats(session_id: str, current_user: CurrentUser):
    """Proxy container stats from Coordinator."""
    await check_session_access(session_id, current_user)
    try:
        return await get_stats(
            session_id,
            user_id=str(current_user.guid),
            admin=current_user.is_superuser,
        )
    except Exception as exc:
        logger.warning("Coordinator stats failed: %s", exc)
        raise HTTPException(
            status_code=502, detail="Failed to get session stats"
        ) from exc


@router.get("/platforms/{media_id}", response_model=list[GamePlatform])
async def coordinator_platforms(
    media_id: UUID,
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
    access_request: UUID | None = None,
):
    """List the platforms a game can be played on (for the player's picker).

    Each entry says whether that platform is already downloaded and whether a
    release is available to acquire, so the UI can offer "Play" vs "Download".
    """
    if access_request:
        from streamarr.modules.acquisition.services.stream_grants import before_start

        permissions = await before_start(
            db, current_user, permissions, media_id, access_request, game=True
        )
    return await _platform_options(media_id, db, current_user, permissions)


async def _platform_options(
    media_id: UUID, db, current_user, permissions
) -> list[GamePlatform]:
    media_item, profile = await _game_target(db, media_id, current_user, permissions)
    if profile is not None:
        return []
    plats = [
        GamePlatform(**p)
        for p in await available_platforms(db, media_item, permissions)
    ]
    installed = {p.platform: p for p in plats if p.downloaded and p.platform != "pc"}
    if installed:
        preferred = roms.preferred_id(current_user, media_id)
        for option in await roms.choices(db, current_user, permissions, media_id):
            if platform := installed.get(option.platform):
                platform.roms.append(
                    RomOption(
                        file_guid=option.guid,
                        name=option.name,
                        selected=str(option.guid) == preferred,
                    )
                )
    return plats


@router.put("/platforms/{media_id}/rom", status_code=204)
async def set_game_rom(
    media_id: UUID,
    body: RomSelection,
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
):
    """Select a file for future launches, never alter a running session."""
    platforms = await _platform_options(media_id, db, current_user, permissions)
    if not any(r.file_guid == body.file_guid for p in platforms for r in p.roms):
        raise HTTPException(404, "ROM not found for this game")
    await roms.save(db, current_user, media_id, body.file_guid)


# ── Steam library link / import ──────────────────────────────────────────────


@router.post("/steam/import", response_model=SteamImportResponse)
async def coordinator_steam_import(
    db: DatabaseSession,
    current_user: CurrentSuperuser,
    permissions: UserPermissionsDep,
):
    """Publish installed titles from the admin's own launcher on explicit request."""
    games = await launchers.steam_games(db, current_user, permissions)
    if not games:
        raise HTTPException(
            status_code=409,
            detail="No installed games found. Start Steam with installation detection first.",
        )

    result = await import_steam_games(db, games)
    if imported := result.get("items"):
        try:
            await worker_task("identify_scanned_media").kiq(game_ids=imported)
        except Exception:
            logger.warning("IGDB lookup could not be queued after Steam import")
    return SteamImportResponse(
        created=int(result.get("created", 0)),
        updated=int(result.get("updated", 0)),
        skipped=int(result.get("skipped", 0)),
        read=len(games),
        items=list(result.get("items", [])),
    )


@router.get("/steam/status", response_model=SteamStatusResponse)
async def coordinator_steam_status(
    db: DatabaseSession, current_user: CurrentUser, permissions: UserPermissionsDep
):
    """Report only the current user's own installed game count."""
    games = await launchers.steam_games(db, current_user, permissions)
    return SteamStatusResponse(linked=games is not None, games=len(games or []))
