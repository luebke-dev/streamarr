"""Admin-only live playback inventory and targeted stop operations."""

import asyncio
import logging
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field

from streamarr.api.dependencies import CurrentSuperuser, DatabaseSession
from streamarr.modules.admin.services.admin_playbacks import (
    add_companions,
    current_players,
    direct_id,
    media_details,
    media_playbacks,
    playback_changed,
    playback_ref,
)
from streamarr.modules.admin.services.system_monitor import playback_resources
from streamarr.modules.devices.schemas.device import DeviceCommandCreate
from streamarr.modules.devices.services import commands
from streamarr.modules.gaming.services import session_control
from streamarr.modules.gaming.services.lightrays import (
    create_lightrays_token,
    request_companion_stop,
)
from streamarr.modules.playback.services import scene_preview
from streamarr.modules.transcoding.services.transcoding_session import (
    get_transcoding_session_service,
)

router = APIRouter()
logger = logging.getLogger(__name__)


@router.get("/active")
async def active_playbacks(
    db: DatabaseSession, admin: CurrentSuperuser, response: Response
):
    response.headers["Cache-Control"] = "private, no-store"
    # The DB session must not be used by concurrent coroutines.
    games, transcodes = await asyncio.gather(
        session_control.admin_game_sessions(db, admin),
        get_transcoding_session_service().get_sessions_with_status(
            active_only=True, auto_cleanup=False
        ),
        return_exceptions=True,
    )
    unavailable = []
    if isinstance(games, Exception):
        unavailable.append("games")
        games = []
    if isinstance(transcodes, Exception):
        unavailable.append("transcodes")
        encoders = []
    else:
        encoders = transcodes.sessions
    try:
        players = await current_players(db)
    except Exception:
        logger.exception("Could not retrieve active players")
        players = []
        unavailable.append("direct")
    rows = media_playbacks(players, encoders)
    add_companions(rows, games)
    await media_details(db, rows)
    for game in games:
        if (game.get("devices") or 0) > 0:
            ticket = create_lightrays_token(
                game["user_id"],
                expires_minutes=1,
                scope="lightrays:ws",
                session_id=f"preview:{game['session_id']}",
            )
            rows.append(
                {
                    **{k: v for k, v in game.items() if k != "companion"},
                    "kind": "game",
                    "preview_ticket": ticket,
                    "user_guid": game["user_id"],
                    "content_title": game.get("title"),
                }
            )
    rows.sort(key=lambda row: row.get("duration_seconds") or 0, reverse=True)
    return {
        "sessions": rows,
        "active_count": len(rows),
        "unavailable": unavailable,
        "resources": await playback_resources() if rows else None,
    }


async def _live_game(session_id, db, admin):
    games = await session_control.admin_game_sessions(db, admin)
    game = next(
        (
            g
            for g in games
            if g["session_id"] == session_id and (g.get("devices") or 0) > 0
        ),
        None,
    )
    if not game:
        raise HTTPException(409, "Game is no longer streaming")
    return game


class GameMessage(BaseModel):
    text: str = Field(min_length=1, max_length=500)


@router.post("/active/game/{session_id}/message")
async def message_game(
    session_id: str, body: GameMessage, db: DatabaseSession, admin: CurrentSuperuser
):
    from streamarr.infrastructure.messaging.websocket import get_websocket_manager

    if not body.text.strip():
        raise HTTPException(422, "Message required")
    game = await _live_game(session_id, db, admin)
    await get_websocket_manager().broadcast_to_resource(
        "user",
        game["user_id"],
        "game_admin_message",
        {"session_id": session_id, "text": body.text.strip()},
    )
    logger.info("Admin %s sent message to game session %s", admin.guid, session_id)
    return {"success": True}


@router.delete("/active/{kind}/{session_id}")
async def stop_playback(
    kind: Literal["direct", "transcode", "game", "pip"],
    session_id: str,
    db: DatabaseSession,
    admin: CurrentSuperuser,
):
    """Revalidate the selected playback; never target a replacement title or a parked game."""
    if kind == "pip":
        sid, _, playback_id = session_id.rpartition(":")
        game = await _live_game(sid, db, admin)
        media = game.get("companion") or {}
        if not playback_id or media.get("playback_id") != playback_id:
            raise HTTPException(409, "Companion playback changed")
        await request_companion_stop(sid, playback_id, media["guid"])
    elif kind == "game":
        game = await _live_game(session_id, db, admin)
        await session_control.stop_game(
            session_id,
            db,
            admin,
            end=True,
            admin_owner=UUID(game["user_id"]),
        )
    else:
        service = get_transcoding_session_service()
        encoders = await service.get_sessions_with_status(
            active_only=True, auto_cleanup=False
        )
        players = await current_players(db)
        if not any(
            row["kind"] == kind and row["session_id"] == session_id
            for row in media_playbacks(players, encoders.sessions)
        ):
            raise HTTPException(409, "Playback is no longer active")
        if kind == "direct":
            device = next(d for d, _ in players if direct_id(d) == session_id)
            await commands.send_device_command(
                device.guid, DeviceCommandCreate(command="stop"), admin, db
            )
        else:
            # Never send a device command based on the title-only legacy match.
            encoder = next(e for e in encoders.sessions if e.session_id == session_id)
            ref = playback_ref(session_id)
            matches = [
                d
                for d, _ in players
                if d.is_playing
                and str(d.user_id) == encoder.user_guid
                and str(d.current_media_guid) == encoder.content_id
                and (d.device_info or {}).get("playback_ref") == ref
            ]
            if len(matches) == 1:
                try:
                    await commands.send_device_command(
                        matches[0].guid, DeviceCommandCreate(command="stop"), admin, db
                    )
                except HTTPException as error:
                    if error.status_code != 409:
                        raise
            result = await service.terminate_session(session_id)
            if not result.get("success"):
                raise HTTPException(409, "Transcode is no longer active")
    await playback_changed()
    logger.info(
        "Admin %s requested stop of %s playback %s", admin.guid, kind, session_id
    )
    return {"success": True}


class PlayerAction(BaseModel):
    command: Literal["pause", "resume", "message"]
    text: str | None = Field(default=None, max_length=500)


async def _player(db, player_id, *, paused=False):
    for device, _ in await current_players(db):
        if direct_id(device) == player_id and bool(device.is_playing) != paused:
            if paused and not (device.device_info or {}).get("playback_clock"):
                break
            return device
    raise HTTPException(409, "Playback state changed")


@router.post("/active/player/{player_id}")
async def control_player(
    player_id: UUID, action: PlayerAction, db: DatabaseSession, admin: CurrentSuperuser
):
    device = await _player(db, str(player_id), paused=action.command == "resume")
    payload = {}
    if action.command == "message":
        if not (action.text or "").strip():
            raise HTTPException(422, "Message required")
        payload = {"text": action.text.strip()}
    await commands.send_device_command(
        device.guid,
        DeviceCommandCreate(command=action.command, payload=payload),
        admin,
        db,
    )
    return {"success": True}


@router.get("/active/player/{player_id}/scene")
async def player_scene(player_id: UUID, db: DatabaseSession, admin: CurrentSuperuser):
    device = await _player(db, str(player_id))
    if (device.current_media_type or "").lower() not in {
        "movie",
        "movies",
        "episode",
        "episodes",
        "video",
    }:
        return Response(status_code=204, headers={"Cache-Control": "private, no-store"})
    return await scene_preview.video_scene_response(
        db, device.current_media_guid, device.current_playback_position or 0
    )


@router.get("/active/pip/{session_id}/scene")
async def companion_scene(
    session_id: str, db: DatabaseSession, admin: CurrentSuperuser
):
    sid, _, playback_id = session_id.rpartition(":")
    game = await _live_game(sid, db, admin)
    media = game.get("companion") or {}
    if media.get("kind") not in {"movie", "episode"} or playback_id != (
        media.get("playback_id") or media.get("guid")
    ):
        raise HTTPException(409, "Companion playback changed")
    return await scene_preview.video_scene_response(
        db, UUID(media["guid"]), int(media["position"])
    )
