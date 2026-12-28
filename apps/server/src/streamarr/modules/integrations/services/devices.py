"""Account-scoped devices shared by REST and MCP."""

from typing import Annotated, Any, Literal, get_args
from uuid import UUID

from pydantic import Field

from streamarr.modules.artwork.services.artwork_storage import owns_artwork
from streamarr.modules.collections.services import playlists as lists
from streamarr.modules.devices.schemas.device import (
    DeviceCommandCreate,
    DeviceSessionPlayCommandCreate,
)
from streamarr.modules.devices.services import sessions as devices
from streamarr.modules.devices.services.commands import send_device_command_by_device_id
from streamarr.modules.integrations.services.access import (
    Account,
    IntegrationError,
    Limit,
    Page,
)
from streamarr.modules.integrations.services.personal_lists import owned_list
from streamarr.modules.libraries.services.library import LibraryService
from streamarr.modules.media.models.media import MediaItem, MediaType
from streamarr.modules.music.services.listening import queue_snapshot
from streamarr.modules.playback.services import history_views as viewing_history
from streamarr.modules.playback.services.source_selection import available_local_items
from streamarr.shared.remote_control import (
    MAX_PLAY_QUEUE_ITEMS,
    PLAYER_ACTIONS,
    MusicQueueOptions,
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
        raise IntegrationError("Device inactive.")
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


def title_ref(row):
    return {
        "media_guid": str(row.guid),
        "title": row.title,
        "media_type": row.media_type.value,
    }


def _capabilities(device):
    caps = devices.device_capabilities_payload(device)
    return {
        "supported_commands": sorted(
            set(caps.supported_commands or []) & (BASIC | PLAYER_ACTIONS.keys())
        ),
        "supports_volume_control": caps.supports_volume_control,
        "supports_play_queue": caps.supports_play_queue,
        "supports_remote_play_media": caps.supports_remote_play_media,
        "game_resolutions": caps.game_resolutions,
    }


def _music_queue(device):
    if device.current_media_type != "audio" or not device.current_media_guid:
        return None
    return queue_snapshot(
        (device.device_info or {}).get("queue_state"), device.current_media_guid
    )


async def player_page(a: Account, rows) -> dict[str, Any]:
    """Project the normal device list without exposing arbitrary device info or IPs."""
    visible = await a.visible_many(
        row.current_media_guid
        for row in rows.items
        if row.current_media_guid and row.is_ws_connected and row.is_active
    )
    titles = await playback_titles(a, visible)
    items = []
    for row in rows.items:
        info = {
            "capabilities": _capabilities(row),
        }
        device = row.model_dump(
            mode="json",
            include={"guid", "name", "platform", "is_ws_connected", "is_active"},
        )
        device["device_info"] = info
        items.append(device)
        if not (row.is_ws_connected and row.is_active):
            continue
        now = devices.now_playing_for_device(row)
        if not now or now.media_guid not in titles:
            continue
        meta = titles[now.media_guid]
        device.update(
            current_media_guid=str(now.media_guid),
            current_media_type=meta["media_type"],
            current_media_title=meta["title"],
            is_playing=now.is_playing,
            current_playback_position=now.position_seconds,
            current_playback_duration=now.duration_seconds,
            playback_updated_at=now.updated_at.isoformat() if now.updated_at else None,
            media_details={
                key: value
                for key, value in meta.items()
                if key not in {"media_guid", "title", "media_type"}
            },
        )
        info["playback_volume"] = now.volume
        if meta["media_type"] == MediaType.SONGS.value and (queue := _music_queue(row)):
            info["queue_state"] = {
                "current_index": queue.index,
                "count": len(queue.ids),
                "shuffle": queue.order is not None
                if queue.repeat is not None
                else None,
                "repeat_mode": queue.repeat,
            }
            if queue.order:
                info["queue_state"]["play_order_index"] = queue.order.index(queue.index)
    return {
        "items": items,
        "total": rows.total,
        "page": rows.page,
        "page_size": rows.page_size,
    }


async def my_devices(a: Account, page: Page = 1, limit: Limit = 20) -> dict[str, Any]:
    rows = await devices.get_my_devices(page, limit, a.user, a.db)
    result = []
    for row in rows.items:
        caps = _capabilities(row)
        result.append(
            {
                "device_guid": str(row.guid),
                "name": row.name,
                "platform": row.platform,
                "online": row.is_active and row.is_ws_connected,
                "controls": caps["supported_commands"],
                "volume": caps["supports_volume_control"],
                "queue": caps["supports_play_queue"],
                "start_playback": caps["supports_remote_play_media"],
                "game_resolutions": caps["game_resolutions"],
            }
        )
    return {"items": result, "total": rows.total, "page": page}


async def playback_titles(
    a: Account, items: dict[UUID, MediaItem]
) -> dict[UUID, dict[str, Any]]:
    """Load visible series, seasons, artists and albums in batches."""
    parents = await a.visible_many(
        item.parent_guid for item in items.values() if item.parent_guid
    )
    ancestors = await a.visible_many(
        item.parent_guid for item in parents.values() if item.parent_guid
    )
    titles = {}
    for item in items.values():
        if item.media_type == MediaType.GAMES:
            continue
        parent = parents.get(item.parent_guid) if item.parent_guid else None
        root = (
            ancestors.get(parent.parent_guid) if parent and parent.parent_guid else None
        )
        show = root if parent and parent.media_type == MediaType.SEASONS else parent
        data = {
            **title_ref(item),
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
        if item.media_type == MediaType.SONGS:
            album = parent if parent and parent.media_type == MediaType.ALBUMS else None
            artist = root if album else parent
            data.update(
                album=album.title if album else None,
                artist=artist.title
                if artist and artist.media_type == MediaType.ARTISTS
                else None,
                track=item.sequence_number,
            )
        art = next(
            (
                row
                for row in (item, parent, root)
                if row and owns_artwork(row.guid, "poster", row.poster_path)
            ),
            None,
        )
        if art:
            data["artwork_guid"] = str(art.guid)
            if art.updated_at:
                data["artwork_updated_at"] = art.updated_at.isoformat()
        titles[item.guid] = data
    return titles


async def active_playbacks(a: Account) -> dict[str, Any]:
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


async def _playable_ids(a: Account, guid: UUID | None, playlist_guid: UUID | None):
    if guid is not None and playlist_guid is not None:
        raise IntegrationError("Select exactly one title or playlist.")
    if playlist_guid:
        from streamarr.modules.media.services.media_access import time_denial

        if time_denial(a.permissions, MediaType.SONGS):
            raise IntegrationError("Music access time is restricted.")
        await owned_list(a, playlist_guid)
        queue = await lists.get_playlist_queue(a.db, playlist_guid, None, 0, a.user)
        ids = [row.media_item_guid for row in queue.items]
        visible = await a.visible_many(ids)
        if any(
            guid not in visible or visible[guid].media_type != MediaType.SONGS
            for guid in ids
        ):
            raise IntegrationError("Select a personal music playlist.")
        return ids, True
    if guid is None:
        raise IntegrationError("Select exactly one title or playlist.")
    from streamarr.modules.media.services.media_access import time_denial

    item = await a.visible(guid)
    if time_denial(a.permissions, item.media_type):
        raise IntegrationError("Library access time is restricted.")
    if item.media_type == MediaType.SHOWS:
        episodes = await viewing_history.get_next_up(
            a.db, a.user, a.permissions, guid, 1, True
        )
        if not episodes:
            raise IntegrationError("No next episode is available.")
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
        raise IntegrationError("Select a playable title.")
    return [item.guid], item.media_type == MediaType.SONGS


async def playback_options(
    a: Account, device_guid: UUID, options: PlaybackOptions
) -> dict[str, Any]:
    device = await own_device(a, device_guid)
    if device.current_media_guid:
        await a.visible(device.current_media_guid)
    return await send(
        a, device, "playback_options", options.model_dump(exclude_none=True)
    )


async def _keep_music_queue(
    a: Account,
    device,
    selected: list[UUID],
    slot: int | None,
) -> tuple[list[UUID], int, MusicQueueOptions]:
    """Start an existing slot or insert after the current song, in a single command."""
    queue = _music_queue(device)
    if not queue:
        raise IntegrationError("Waiting for the current queue.")
    ids = queue.ids
    visible = await a.visible_many(ids)
    if any(
        item not in visible or visible[item].media_type != MediaType.SONGS
        for item in ids
    ):
        raise IntegrationError("Music queue unavailable.")
    options = MusicQueueOptions.model_validate(
        queue.model_dump(exclude={"index", "ids"})
    )
    if slot is not None:
        # A stale browser must not play another title at what used to be this slot.
        if not 0 <= slot < len(ids) or selected != [ids[slot]]:
            raise IntegrationError("The music queue changed. Open it again.")
        return ids, slot, options
    if len(ids) + len(selected) > MAX_PLAY_QUEUE_ITEMS:
        raise IntegrationError("Queue too large.")
    start = queue.index + 1
    if queue.order is not None:
        order = [i if i < start else i + len(selected) for i in queue.order]
        pos = order.index(queue.index) + 1
        order[pos:pos] = range(start, start + len(selected))
        options.order = order
    return ids[:start] + selected + ids[start:], start, options


async def play_on_device(
    a: Account,
    device_guid: UUID,
    guid: UUID | None = None,
    playlist_guid: UUID | None = None,
    start_seconds: Seconds | None = None,
    mode: QueueMode = "play_now",
    start_index: Annotated[int, Field(ge=0, lt=MAX_PLAY_QUEUE_ITEMS)] = 0,
    *,
    keep_queue: bool = False,
    queue_slot: int | None = None,
) -> dict[str, Any]:
    device = await own_device(a, device_guid)
    if queue_slot is not None and (not keep_queue or playlist_guid is not None):
        raise IntegrationError("Select one entry in the current queue.")
    ids, music = await _playable_ids(a, guid, playlist_guid)
    if not music and (mode != "play_now" or keep_queue):
        raise IntegrationError("Queue modes apply to music only.")
    local = await available_local_items(a.db, ids)
    available = [guid for guid in ids if guid in local]
    if not available:
        raise IntegrationError(
            "No local files. Request a download separately with confirmation."
        )
    if len(available) > MAX_PLAY_QUEUE_ITEMS or start_index >= len(available):
        raise IntegrationError("Use a smaller queue or select a valid start index.")
    count = len(available)
    options = None
    if keep_queue:
        if mode != "play_now" or start_index:
            raise IntegrationError("Use play_now to insert a selection.")
        available, start_index, options = await _keep_music_queue(
            a, device, available, queue_slot
        )
    body = DeviceSessionPlayCommandCreate(
        media_type="audio" if music else None,
        music=options,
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
        "queued": count,
        "skipped_missing": len(ids) - count,
    }


async def control_playback(
    a: Account,
    device_guid: UUID,
    action: Action,
    seconds: Seconds | None = None,
    volume: Volume | None = None,
) -> dict[str, Any]:
    device = await own_device(a, device_guid)
    if device.current_media_guid:
        await a.visible(device.current_media_guid)
    payload = {}
    if (action == "volume") != (volume is not None) or (
        action == "seek" and seconds is None
    ):
        raise IntegrationError("Supply the required seconds or volume for this action.")
    if volume is not None:
        payload["level"] = volume
    if seconds is not None:
        if action not in {"seek", "skip_forward", "skip_backward"}:
            raise IntegrationError("This action takes no position.")
        payload["position" if action == "seek" else "seconds"] = seconds
    return await send(a, device, action, payload)


async def transfer_playback(
    a: Account, source_guid: UUID, target_guid: UUID, *, expected: UUID | None = None
) -> dict[str, Any]:
    if source_guid == target_guid:
        raise IntegrationError("Choose two different devices.")
    source = await own_device(a, source_guid)
    target = await own_device(a, target_guid)
    now = devices.now_playing_for_device(source)
    if (
        not now
        or not now.media_guid
        or (expected is not None and now.media_guid != expected)
        or not now.is_playing
        or now.media_type not in {"movie", "episode", "music", "audio", "audiobook"}
    ):
        raise IntegrationError("Choose an actively playing source.")
    await a.visible(now.media_guid)
    payload = ReceivePlayback(
        source_device_id=source.device_id, media_guid=now.media_guid
    )
    return await send(a, target, "receive_playback", payload.model_dump(mode="json"))
