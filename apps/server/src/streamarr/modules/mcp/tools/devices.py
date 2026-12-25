"""End-user remote controls using Streamarr's device and queue contracts."""

from typing import Annotated, Any, Literal, get_args
from uuid import UUID

from mcp.server.fastmcp import Context
from mcp.server.fastmcp.exceptions import ToolError
from pydantic import Field

from streamarr.modules.collections.services import playlists as lists
from streamarr.modules.devices.schemas.device import (
    DeviceCommandCreate,
    DeviceSessionPlayCommandCreate,
)
from streamarr.modules.devices.services import sessions as devices
from streamarr.modules.devices.services.commands import send_device_command_by_device_id
from streamarr.modules.libraries.services.library import LibraryService
from streamarr.modules.mcp.access import Account, Limit, Page, account
from streamarr.modules.mcp.tools.personal_lists import owned_list
from streamarr.modules.media.models.media import MediaItem, MediaType
from streamarr.modules.playback.services import history_views as viewing_history
from streamarr.modules.playback.services.source_selection import available_local_items
from streamarr.shared.remote_control import (
    MAX_PLAY_QUEUE_ITEMS,
    PLAYER_ACTIONS,
    PlaybackOptions,
    ReceivePlayback,
    RemoteControlCommand,
)

Seconds = Annotated[int, Field(ge=0, le=864000)]
Volume = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]
Action = Literal[
    "pause",
    "resume",
    "stop",
    "seek",
    "volume",
    "mute",
    "next",
    "previous",
    "skip_forward",
    "skip_backward",
]
QueueMode = Literal["play_now", "play_next", "play_last", "play_shuffle"]
BASIC = {*get_args(Action), "play_command", "play_queue"}


async def own_device(a: Account, guid: UUID):
    device = await devices.get_my_device(guid, a.user, a.db)
    if not device.is_active:
        raise ToolError("Device inactive.")
    return device


async def send(
    a: Account, device, command: RemoteControlCommand, payload: dict[str, Any]
) -> dict[str, Any]:
    result = await send_device_command_by_device_id(
        device.device_id,
        DeviceCommandCreate(command=command, payload=payload),
        a.user,
        a.db,
    )
    return {
        "device_guid": str(device.guid),
        "command": command,
        "status": result.status,
    }


def _item(row):
    return {
        "media_guid": str(row.guid),
        "title": row.title,
        "media_type": row.media_type.value,
    }


async def my_devices(ctx: Context, page: Page = 1, limit: Limit = 20) -> dict[str, Any]:
    """List my devices, controls and game_resolutions for play_game. Use the device GUID for all actions."""
    a = account(ctx)
    rows = await devices.get_my_devices(page, limit, a.user, a.db)
    result = []
    for row in rows.items:
        caps = devices.device_capabilities_payload(row)
        result.append(
            {
                "device_guid": str(row.guid),
                "name": row.name,
                "platform": row.platform,
                "online": row.is_active and row.is_ws_connected,
                "controls": sorted(
                    set(caps.supported_commands or []) & (BASIC | PLAYER_ACTIONS.keys())
                ),
                "volume": caps.supports_volume_control,
                "queue": caps.supports_play_queue,
                "start_playback": caps.supports_remote_play_media,
                "game_resolutions": caps.game_resolutions,
            }
        )
    return {"items": result, "total": rows.total, "page": page}


async def playback_titles(
    a: Account, items: dict[UUID, MediaItem]
) -> dict[UUID, dict[str, Any]]:
    """Resolve visible playback titles and episode parents from the catalog in batches."""
    parents = await a.visible_many(
        item.parent_guid
        for item in items.values()
        if item.media_type == MediaType.EPISODES and item.parent_guid
    )
    shows = await a.visible_many(
        [
            item.parent_guid
            for item in parents.values()
            if item.media_type == MediaType.SEASONS and item.parent_guid
        ]
    )
    titles = {}
    for item in items.values():
        if item.media_type == MediaType.GAMES:
            continue
        parent = parents.get(item.parent_guid) if item.parent_guid else None
        show = (
            shows.get(parent.parent_guid)
            if parent and parent.parent_guid and parent.media_type == MediaType.SEASONS
            else parent
        )
        titles[item.guid] = {
            **_item(item),
            "show_title": show.title
            if show and show.media_type == MediaType.SHOWS
            else None,
            "episode": item.sequence_number
            if item.media_type == MediaType.EPISODES
            else None,
            "season": parent.sequence_number
            if parent and parent.media_type == MediaType.SEASONS
            else None,
        }
    return titles


async def active_playbacks(ctx: Context) -> dict[str, Any]:
    """List my primary players with title, episode, position and duration. For games and their companion media, use my_game_sessions."""
    a = account(ctx)
    sessions = await devices.list_my_active_device_sessions(a.user, a.db)
    active = [
        s
        for s in sessions.items
        if s.current_media_guid and s.playback_state in {"playing", "paused"}
    ]
    items = await a.visible_many(s.current_media_guid for s in active)
    titles = await playback_titles(a, items)
    result = [
        {
            **titles[s.current_media_guid],
            "device_guid": str(s.device_guid),
            "device_name": s.device_name,
            "state": s.playback_state,
            "position_seconds": s.current_playback_position,
            "duration_seconds": s.current_playback_duration,
        }
        for s in active
        if s.current_media_guid in titles
    ]
    return {"items": result}


async def playback_queue(
    ctx: Context, device_guid: UUID, page: Page = 1, limit: Limit = 20
) -> dict[str, Any]:
    """Read the selected player's reported queue, current index, shuffle and repeat."""
    a = account(ctx)
    device = await own_device(a, device_guid)
    queue = devices.queue_state_for_device(device)
    ids = []
    offset = (page - 1) * limit
    for index, row in enumerate(queue.items[offset : offset + limit], offset):
        try:
            ids.append((index, UUID(str(row.get("media_guid") or row.get("guid")))))
        except ValueError:
            continue
    items = await a.visible_many([guid for _, guid in ids])
    return {
        "items": [{"index": i, **_item(items[g])} for i, g in ids if g in items],
        "current_index": queue.current_index,
        "shuffle": queue.shuffle,
        "repeat": queue.repeat_mode,
        "has_more": len(queue.items) > offset + limit,
    }


async def _playable_ids(a: Account, guid: UUID | None, playlist_guid: UUID | None):
    if guid is not None and playlist_guid is not None:
        raise ToolError("Select exactly one title or playlist.")
    if playlist_guid:
        await owned_list(a, playlist_guid)
        queue = await lists.get_playlist_queue(a.db, playlist_guid, None, 0, a.user)
        ids = [row.media_item_guid for row in queue.items]
        visible = await a.visible_many(ids)
        if any(
            guid not in visible or visible[guid].media_type != MediaType.SONGS
            for guid in ids
        ):
            raise ToolError("Select a personal music playlist.")
        return ids, True
    if guid is None:
        raise ToolError("Select exactly one title or playlist.")
    item = await a.visible(guid)
    if item.media_type == MediaType.SHOWS:
        episodes = await viewing_history.get_next_up(
            a.db, a.user, a.permissions, guid, 1, True
        )
        if not episodes:
            raise ToolError("No next episode is available.")
        item = await a.visible(episodes[0].episode.guid)
    if item.media_type in {MediaType.ARTISTS, MediaType.ALBUMS}:
        tracks = await LibraryService(a.db).get_music_tracks_bulk(
            [item], a.user, a.permissions
        )
        return [track.guid for track in tracks.get(item.guid, [])], True
    if item.media_type not in {
        MediaType.MOVIES,
        MediaType.EPISODES,
        MediaType.BOOKS,
        MediaType.AUDIOBOOK_CHAPTERS,
        MediaType.SONGS,
    }:
        raise ToolError("Select a playable title.")
    return [item.guid], item.media_type == MediaType.SONGS


async def play_on_device(
    ctx: Context,
    device_guid: UUID,
    guid: UUID | None = None,
    playlist_guid: UUID | None = None,
    start_seconds: Seconds | None = None,
    mode: QueueMode = "play_now",
    start_index: Annotated[int, Field(ge=0, lt=MAX_PLAY_QUEUE_ITEMS)] = 0,
) -> dict[str, Any]:
    """Start or resume a local movie, show, episode, audiobook, song, album, artist or music playlist.
    Omit start_seconds to use saved progress. Queue modes apply to music. Missing files never request a download."""
    a = account(ctx)
    device = await own_device(a, device_guid)
    ids, music = await _playable_ids(a, guid, playlist_guid)
    if not music and mode != "play_now":
        raise ToolError("Queue modes apply to music only.")
    local = await available_local_items(a.db, ids)
    available = [guid for guid in ids if guid in local]
    if not available:
        raise ToolError(
            "No local files. Request a download separately with confirmation."
        )
    if len(available) > MAX_PLAY_QUEUE_ITEMS or start_index >= len(available):
        raise ToolError("Use a smaller queue or select a valid start index.")
    body = DeviceSessionPlayCommandCreate(
        media_type="audio" if music else None,
        item_ids=available,
        play_command=mode,
        start_position_seconds=start_seconds,
        start_index=start_index,
    )
    result = await devices.send_device_session_play_command(
        device.device_id, body, a.user, a.db
    )
    return {
        "device_guid": str(device_guid),
        "status": result.status,
        "mode": mode,
        "queued": len(available),
        "skipped_missing": len(ids) - len(available),
    }


async def control_playback(
    ctx: Context,
    device_guid: UUID,
    action: Action,
    seconds: Seconds | None = None,
    volume: Volume | None = None,
) -> dict[str, Any]:
    """Control my player. Use seconds for absolute seek or relative skips. Volume ranges from 0 to 1."""
    a = account(ctx)
    device = await own_device(a, device_guid)
    if device.current_media_guid:
        await a.visible(device.current_media_guid)
    payload = {}
    if (action == "volume") != (volume is not None) or (
        action == "seek" and seconds is None
    ):
        raise ToolError("Supply the required seconds or volume for this action.")
    if volume is not None:
        payload["level"] = volume
    if seconds is not None:
        if action not in {"seek", "skip_forward", "skip_backward"}:
            raise ToolError("This action takes no position.")
        payload["position" if action == "seek" else "seconds"] = seconds
    return await send(a, device, action, payload)


async def playback_options(
    ctx: Context, device_guid: UUID, options: PlaybackOptions
) -> dict[str, Any]:
    """Set audio or subtitle track (-1 disables subtitles), or music repeat, shuffle and sleep timer (0 cancels)."""
    a = account(ctx)
    device = await own_device(a, device_guid)
    if device.current_media_guid:
        await a.visible(device.current_media_guid)
    return await send(
        a, device, "playback_options", options.model_dump(exclude_none=True)
    )


async def transfer_playback(
    ctx: Context, source_guid: UUID, target_guid: UUID
) -> dict[str, Any]:
    """Ask my second device to take over current playback. Only confirmed playback pauses the source."""
    a = account(ctx)
    if source_guid == target_guid:
        raise ToolError("Choose two different devices.")
    source = await own_device(a, source_guid)
    target = await own_device(a, target_guid)
    now = devices.now_playing_for_device(source)
    if (
        not now
        or not now.media_guid
        or not now.is_playing
        or now.media_type not in {"movie", "episode", "music", "audio"}
    ):
        raise ToolError("Choose an actively playing source.")
    await a.visible(now.media_guid)
    payload = ReceivePlayback(
        source_device_id=source.device_id, media_guid=now.media_guid
    )
    return await send(a, target, "receive_playback", payload.model_dump(mode="json"))
