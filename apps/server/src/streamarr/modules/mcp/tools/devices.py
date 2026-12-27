"""End-user remote controls using Streamarr's device and queue contracts."""

from typing import Annotated, Any
from uuid import UUID

from mcp.server.fastmcp import Context
from pydantic import Field

from streamarr.modules.devices.services.sessions import queue_state_for_device
from streamarr.modules.integrations.services import devices
from streamarr.modules.integrations.services.devices import (
    Action,
    QueueMode,
    Seconds,
    Volume,
    own_device,
    title_ref,
)
from streamarr.modules.mcp.access import Limit, Page, account
from streamarr.shared.remote_control import (
    MAX_PLAY_QUEUE_ITEMS,
    PlaybackOptions,
)


async def my_devices(ctx: Context, page: Page = 1, limit: Limit = 20) -> dict[str, Any]:
    """List my devices, controls and game_resolutions for play_game. Use the device GUID for all actions."""
    return await devices.my_devices(account(ctx), page, limit)


async def active_playbacks(ctx: Context) -> dict[str, Any]:
    """List my primary players with title, episode, position and duration. For games and their companion media, use my_game_sessions."""
    return await devices.active_playbacks(account(ctx))


async def playback_queue(
    ctx: Context, device_guid: UUID, page: Page = 1, limit: Limit = 20
) -> dict[str, Any]:
    """Read the selected player's reported queue, current index, shuffle and repeat."""
    a = account(ctx)
    device = await own_device(a, device_guid)
    queue = queue_state_for_device(device)
    ids = []
    offset = (page - 1) * limit
    for index, row in enumerate(queue.items[offset : offset + limit], offset):
        try:
            ids.append((index, UUID(str(row.get("media_guid") or row.get("guid")))))
        except ValueError:
            continue
    items = await a.visible_many([guid for _, guid in ids])
    return {
        "items": [{"index": i, **title_ref(items[g])} for i, g in ids if g in items],
        "current_index": queue.current_index,
        "shuffle": queue.shuffle,
        "repeat": queue.repeat_mode,
        "has_more": len(queue.items) > offset + limit,
    }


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
    return await devices.play_on_device(
        account(ctx), device_guid, guid, playlist_guid, start_seconds, mode, start_index
    )


async def control_playback(
    ctx: Context,
    device_guid: UUID,
    action: Action,
    seconds: Seconds | None = None,
    volume: Volume | None = None,
) -> dict[str, Any]:
    """Control my player. Use seconds for absolute seek or relative skips. Volume ranges from 0 to 1."""
    return await devices.control_playback(
        account(ctx), device_guid, action, seconds, volume
    )


async def playback_options(
    ctx: Context, device_guid: UUID, options: PlaybackOptions
) -> dict[str, Any]:
    """Set audio or subtitle track (-1 disables subtitles), or music repeat, shuffle and sleep timer (0 cancels)."""
    return await devices.playback_options(account(ctx), device_guid, options)


async def transfer_playback(
    ctx: Context, source_guid: UUID, target_guid: UUID
) -> dict[str, Any]:
    """Ask my second device to take over current playback. Only confirmed playback pauses the source."""
    return await devices.transfer_playback(account(ctx), source_guid, target_guid)
