"""Account-scoped games shared by REST and MCP."""

from typing import Any
from uuid import UUID

from streamarr.modules.auth.security.mcp_permissions import McpPermission
from streamarr.modules.devices.services.sessions import device_capabilities_payload
from streamarr.modules.gaming.services import (
    coordinator,
    session_control,
    session_updates,
)
from streamarr.modules.integrations.services.access import Account, IntegrationError
from streamarr.modules.integrations.services.devices import (
    own_device,
    playback_titles,
    send,
)
from streamarr.modules.media.models.media import AvailabilityStatus, MediaType
from streamarr.shared.remote_control import (
    GameResolution,
    PlayGame,
)

COMPANION_TYPES = {
    "movie": MediaType.MOVIES,
    "episode": MediaType.EPISODES,
    "song": MediaType.SONGS,
}


def _active_companions(cards: list[dict]) -> dict[str, tuple[UUID, dict]]:
    reported = {}
    for card in cards:
        if not card.get("devices") or card.get("parked"):
            continue
        context = card.get("context") or {}
        media = context.get("media") or {}
        if not coordinator.active_companion(
            media, context.get("media_age_seconds", -1)
        ):
            continue
        try:
            guid = UUID(str(media["guid"]))
        except ValueError:
            continue
        reported[card["session_id"]] = (guid, media)
    return reported


async def owned_games(a: Account, *, include_activity: bool = False):
    cards = await session_updates.personal_session_cards(
        a.user, a.permissions, a.db, previews=False
    )
    # Input and snapshot keys can list sessions even without the Games grant.
    companions = {}
    if include_activity and {McpPermission.GAMES, McpPermission.ACTIVITY} <= a.grants:
        companions = _active_companions(cards)
    ids = [UUID(c["media_id"]) for c in cards if c.get("media_id")]
    ids.extend(guid for guid, _ in companions.values())
    media = await a.visible_many(ids)
    result = {}
    for card in cards:
        game = media.get(UUID(card["media_id"])) if card.get("media_id") else None
        if game and game.media_type == MediaType.GAMES:
            result[card["session_id"]] = {
                "session_id": card["session_id"],
                "media_guid": str(game.guid),
                "title": game.title,
                "connected_devices": card.get("devices", 0),
                "resolution": (card.get("context") or {}).get("resolution") or None,
                "idle_seconds": card.get("input_idle_seconds"),
            }
    if companions:
        titles = await playback_titles(a, media)
        for sid, (guid, report) in companions.items():
            title = titles.get(guid)
            if (
                sid in result
                and title
                and title["media_type"] == COMPANION_TYPES.get(report["kind"])
            ):
                result[sid]["companion"] = {
                    **title,
                    "state": "playing",
                    "position_seconds": report.get("position"),
                    "duration_seconds": report.get("duration"),
                }
    return result


async def owned_game(a: Account, session_id: str):
    session = (await owned_games(a)).get(session_id)
    if not session:
        raise IntegrationError("Game session unavailable.")
    return session


async def play_game(
    a: Account,
    device_guid: UUID,
    game_guid: UUID,
    session_id: str | None = None,
    resolution: GameResolution = "auto",
) -> dict[str, Any]:
    if not a.permissions or a.permissions.max_game_streams <= 0:
        raise IntegrationError("Game streaming is disabled for this account.")
    from streamarr.modules.media.services.media_access import time_denial

    if time_denial(a.permissions, MediaType.GAMES):
        raise IntegrationError("Game access time is restricted.")
    target = await own_device(a, device_guid)
    game = await a.visible(game_guid)
    from streamarr.modules.gaming.services.container_profiles import permitted_game

    if game.media_type != MediaType.GAMES or not await permitted_game(
        a.db, game, a.permissions, installed=True
    ):
        raise IntegrationError("Select a game.")
    sessions = [
        s for s in (await owned_games(a)).values() if s["media_guid"] == str(game.guid)
    ]
    if not session_id and len(sessions) == 1:
        session_id = sessions[0]["session_id"]
    if sessions or session_id:
        if not any(row["session_id"] == session_id for row in sessions):
            raise IntegrationError("Select one of your running sessions for this game.")
    elif game.availability_status != AvailabilityStatus.AVAILABLE:
        raise IntegrationError("Select an installed game.")
    if not session_id and resolution != "auto":
        choices = device_capabilities_payload(target).game_resolutions
        if resolution not in choices:
            raise IntegrationError(
                "Choose auto or an advertised game resolution for this device."
            )
    replace = None
    if target.current_media_guid and target.current_media_type in {
        "movie",
        "episode",
        "video",
    }:
        a.require(McpPermission.CONTROL)
        replace = target.current_media_guid
    body = PlayGame(
        media_guid=game.guid,
        session_id=session_id,
        resolution=None if session_id else resolution,
        replace_media_id=replace,
    )
    result = await send(
        a, target, "play_game", body.model_dump(mode="json", exclude_none=True)
    )
    return {
        **result,
        "resolution": "existing" if session_id else resolution,
        "may_need_confirmation": bool(replace and target.is_playing),
    }


async def end_game(a: Account, session_id: str) -> dict[str, Any]:
    await owned_game(a, session_id)
    await session_control.stop_game(session_id, a.db, a.user, end=True)
    return {"session_id": session_id, "status": "end_requested"}
