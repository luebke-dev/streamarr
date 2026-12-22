"""Personal Lightrays sessions, using the normal game client for rendering and input."""

from typing import Any, Literal
from uuid import UUID

from fastapi import Response
from mcp.server.fastmcp import Context
from mcp.server.fastmcp.exceptions import ToolError
from pydantic import StrictBool

from streamarr.modules.auth.security.mcp_permissions import McpPermission
from streamarr.modules.gaming.routes import lightrays
from streamarr.modules.mcp.access import Account, account
from streamarr.modules.mcp.tools.devices import Seconds, Volume, own_device, send
from streamarr.modules.media.models.media import AvailabilityStatus, MediaType
from streamarr.modules.playback.services.source_selection import local_source
from streamarr.shared.remote_control import GameMedia, ParkGame, PlayGame


async def _owned_games(a: Account):
    cards = await lightrays.active_sessions(
        a.db, a.user, a.permissions, Response(), False, False
    )
    media = await a.visible_many(
        [UUID(c["media_id"]) for c in cards if c.get("media_id")]
    )
    result = {}
    for card in cards:
        game = media.get(UUID(card["media_id"])) if card.get("media_id") else None
        if game and game.media_type == MediaType.GAMES:
            result[card["session_id"]] = {
                "session_id": card["session_id"],
                "media_guid": str(game.guid),
                "title": game.title,
                "connected_devices": card.get("devices", 0),
                "idle_seconds": card.get("input_idle_seconds"),
            }
    return result


async def _owned_game(a: Account, session_id: str):
    session = (await _owned_games(a)).get(session_id)
    if not session:
        raise ToolError("Game session unavailable.")
    return session


async def my_game_sessions(ctx: Context) -> dict[str, Any]:
    """List my running or parked games without connection tickets or private session metadata."""
    return {"items": list((await _owned_games(account(ctx))).values())}


async def play_game(
    ctx: Context,
    device_guid: UUID,
    game_guid: UUID,
    session_id: str | None = None,
) -> dict[str, Any]:
    """Open an installed game on my client. Automatically join my existing session without disconnecting other players."""
    a = account(ctx)
    if not a.permissions or a.permissions.max_game_streams <= 0:
        raise ToolError("Game streaming is disabled for this account.")
    target = await own_device(a, device_guid)
    game = await a.visible(game_guid)
    if game.media_type != MediaType.GAMES:
        raise ToolError("Select a game.")
    sessions = [
        s for s in (await _owned_games(a)).values() if s["media_guid"] == str(game.guid)
    ]
    if not session_id and len(sessions) == 1:
        session_id = sessions[0]["session_id"]
    if sessions or session_id:
        if not any(row["session_id"] == session_id for row in sessions):
            raise ToolError("Select one of your running sessions for this game.")
    elif game.availability_status != AvailabilityStatus.AVAILABLE:
        raise ToolError("Select an installed game.")
    body = PlayGame(media_guid=game.guid, session_id=session_id)
    return await send(
        a, target, "play_game", body.model_dump(mode="json", exclude_none=True)
    )


async def park_game(ctx: Context, device_guid: UUID, session_id: str) -> dict[str, Any]:
    """Disconnect my selected client, keeping the server game and any broadcast active."""
    a = account(ctx)
    target = await own_device(a, device_guid)
    game = await _owned_game(a, session_id)
    body = ParkGame(media_guid=game["media_guid"], session_id=session_id)
    return await send(a, target, "park_game", body.model_dump(mode="json"))


async def game_media(
    ctx: Context,
    device_guid: UUID,
    session_id: str,
    action: Literal[
        "play", "pause", "resume", "seek", "next", "previous", "stop", "volume"
    ],
    item_guid: UUID | None = None,
    seconds: Seconds | None = None,
    volume: Volume | None = None,
) -> dict[str, Any]:
    """Start a local movie, episode or song alongside the game, or control that companion player. Requires control and games."""
    a = account(ctx)
    a.require(McpPermission.CONTROL)
    target = await own_device(a, device_guid)
    game = await _owned_game(a, session_id)
    body = GameMedia(
        media_guid=game["media_guid"],
        session_id=session_id,
        action=action,
        item_guid=item_guid,
        position=seconds,
        level=volume,
    )
    payload = body.model_dump(mode="json", exclude_none=True)
    if item_guid:
        item = await a.visible(item_guid)
        if item.media_type not in {
            MediaType.MOVIES,
            MediaType.EPISODES,
            MediaType.SONGS,
        } or not await local_source(a.db, item_guid):
            raise ToolError("Choose a local movie, episode or song.")
    return await send(a, target, "game_media", payload)


async def end_game(
    ctx: Context, session_id: str, confirmed: StrictBool = False
) -> dict[str, Any]:
    """End my game on all devices. Ask the user about unsaved progress before setting confirmed=true."""
    if confirmed is not True:
        raise ToolError("Explicit confirmation required before ending a game.")
    a = account(ctx)
    await _owned_game(a, session_id)
    await lightrays.end_own_session(
        lightrays.SessionRequest(session_id=session_id), a.db, a.user
    )
    return {"session_id": session_id, "status": "end_requested"}
