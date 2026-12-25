"""Playback state, queue snapshots and commands for personal devices."""

from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.infrastructure.messaging import websocket
from streamarr.modules.devices.models.device import Device
from streamarr.modules.devices.schemas.device import (
    DeviceActiveSessionRead,
    DeviceActiveSessionsResponse,
    DeviceCapabilitiesResponse,
    DeviceCommandCreate,
    DeviceListResponse,
    DeviceNowPlayingRead,
    DeviceRead,
    DeviceSessionPlayCommandCreate,
    DeviceSessionQueueState,
)
from streamarr.modules.devices.services import commands
from streamarr.modules.devices.services.device import DeviceService
from streamarr.modules.users.models.user import User


async def get_my_devices(
    page: int, page_size: int, current_user: User, session: AsyncSession
):
    service = DeviceService(session)
    skip = (page - 1) * page_size

    devices = await service.get_by_user(current_user.guid, skip=skip, limit=page_size)
    total = await service.count_by_user(current_user.guid)

    # Enrich devices with WebSocket connection status
    manager = websocket.get_websocket_manager()
    connected_ids = manager.get_connected_device_ids_for_user(str(current_user.guid))

    items = [service.enrich_device_read(d, connected_ids) for d in devices]

    return DeviceListResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
    )


async def get_my_device(device_guid: UUID, current_user: User, session: AsyncSession):
    service = DeviceService(session)
    device = await service.get_by_id(device_guid)

    if not device or device.user_id != current_user.guid:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Device not found",
        )

    return DeviceRead.model_validate(device)


def device_capabilities_payload(device) -> DeviceCapabilitiesResponse:
    device_info = (
        dict(device.device_info) if isinstance(device.device_info, dict) else {}
    )
    capabilities = device_info.get("capabilities")
    if not isinstance(capabilities, dict):
        capabilities = {}
    return DeviceCapabilitiesResponse(
        device_guid=device.guid,
        device_id=device.device_id,
        **capabilities,
    )


def _user_display_name(user: User | None) -> str | None:
    if not user:
        return None
    return f"{user.first_name} {user.last_name}".strip() or user.email


async def active_session_read(
    session: AsyncSession,
    item: dict,
) -> DeviceActiveSessionRead | None:
    try:
        user_guid = UUID(str(item["user_id"]))
    except (KeyError, TypeError, ValueError):
        return None

    device_id = str(item.get("device_id") or "")
    if not device_id:
        return None

    user = await session.get(User, user_guid)
    device = await session.scalar(
        select(Device)
        .where(Device.user_id == user_guid)
        .where(Device.device_id == device_id)
    )
    is_playing = device.is_playing if device else False
    position = device.current_playback_position if device else 0
    duration = device.current_playback_duration if device else 0
    playback_state = (
        "playing"
        if is_playing
        else "paused"
        if device and device.current_media_guid
        else "idle"
    )
    progress_percentage = (
        round(max(0, min(position, duration)) / duration * 100, 2) if duration else None
    )

    return DeviceActiveSessionRead(
        user_id=user_guid,
        user_email=user.email if user else None,
        user_name=_user_display_name(user),
        device_guid=device.guid if device else None,
        device_id=device_id,
        device_name=device.name if device else None,
        browser=device.browser if device else None,
        platform=device.platform if device else None,
        connection_count=item.get("connection_count", 0),
        subscription_count=item.get("subscription_count", 0),
        connected_at=item["connected_at"],
        last_seen_at=item["last_seen_at"],
        playback_state=playback_state,
        is_playing=is_playing,
        current_media_type=device.current_media_type if device else None,
        current_media_guid=device.current_media_guid if device else None,
        current_media_title=device.current_media_title if device else None,
        current_playback_position=position,
        current_playback_duration=duration,
        progress_percentage=progress_percentage,
    )


async def active_sessions_response(
    session: AsyncSession,
    *,
    user_id: UUID | None = None,
) -> DeviceActiveSessionsResponse:
    manager = websocket.get_websocket_manager()
    raw_sessions = manager.get_active_device_sessions(
        str(user_id) if user_id else None,
    )
    items = []
    for raw_session in raw_sessions:
        active_session = await active_session_read(session, raw_session)
        if active_session is not None:
            items.append(active_session)
    return DeviceActiveSessionsResponse(items=items, total=len(items))


def _playback_state_for_device(device: Device) -> str:
    if device.is_playing:
        return "playing"
    if device.current_media_guid:
        return "paused"
    return "idle"


def _progress_percentage(position: int, duration: int) -> float | None:
    if not duration:
        return None
    return round(max(0, min(position, duration)) / duration * 100, 2)


def now_playing_for_device(device: Device) -> DeviceNowPlayingRead | None:
    if (
        not device.current_media_guid
        and not device.current_media_title
        and not device.is_playing
        and not device.current_playback_position
        and not device.current_playback_duration
    ):
        return None
    position = device.current_playback_position or 0
    duration = device.current_playback_duration or 0
    info = device.device_info if isinstance(device.device_info, dict) else {}
    volume = info.get("playback_volume")
    return DeviceNowPlayingRead(
        volume=volume if type(volume) in (float, int) and 0 <= volume <= 1 else None,
        media_guid=device.current_media_guid,
        media_type=device.current_media_type,
        media_title=device.current_media_title,
        position_seconds=position,
        duration_seconds=duration,
        is_playing=device.is_playing,
        playback_state=_playback_state_for_device(device),
        progress_percentage=_progress_percentage(position, duration),
        updated_at=device.playback_updated_at,
    )


def queue_state_for_device(device: Device) -> DeviceSessionQueueState:
    device_info = device.device_info if isinstance(device.device_info, dict) else {}
    raw_queue = device_info.get("queue_state") or device_info.get("current_queue") or {}
    if not isinstance(raw_queue, dict):
        return DeviceSessionQueueState()
    items = raw_queue.get("items")
    if not isinstance(items, list):
        items = []
    start_index = raw_queue.get("start_index")
    current_index = raw_queue.get("current_index")
    return DeviceSessionQueueState(
        items=[item for item in items if isinstance(item, dict)],
        start_index=start_index if isinstance(start_index, int) else 0,
        current_index=current_index if isinstance(current_index, int) else None,
        repeat_mode=raw_queue.get("repeat_mode")
        if isinstance(raw_queue.get("repeat_mode"), str)
        else None,
        order=raw_queue.get("order"),
        radio_seed=raw_queue.get("radio_seed"),
        local_only=raw_queue.get("local_only") is True,
        shuffle=raw_queue.get("shuffle")
        if isinstance(raw_queue.get("shuffle"), bool)
        else None,
        updated_at=device.updated_at,
    )


async def list_my_active_device_sessions(current_user: User, session: AsyncSession):
    return await active_sessions_response(session, user_id=current_user.guid)


async def send_device_session_play_command(
    device_id: str,
    body: DeviceSessionPlayCommandCreate,
    current_user: User,
    session: AsyncSession,
):
    if body.start_index is not None and body.start_index >= len(body.item_ids):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="start_index is outside the item list",
        )

    start_position_seconds = body.start_position_seconds
    if start_position_seconds is None and body.start_position_ticks is not None:
        start_position_seconds = body.start_position_ticks // 10_000_000

    payload: dict[str, object] = {
        "item_ids": [str(item_id) for item_id in body.item_ids],
        "play_command": body.play_command,
    }
    if body.media_type:
        payload["media_type"] = body.media_type
    if body.media_type == "audio" and body.music is not None:
        try:
            body.music.validate_order(len(body.item_ids))
        except ValueError as exc:
            raise HTTPException(422, "Invalid music order") from exc
        payload["music"] = body.music.model_dump(mode="json", exclude_defaults=True)
    if (
        body.replace_media_id
        and body.media_type == "audio"
        and body.play_command == "play_now"
    ):
        payload["replace_media_id"] = str(body.replace_media_id)
    if start_position_seconds is not None:
        payload["start_position_seconds"] = start_position_seconds
    if body.start_position_ticks is not None:
        payload["start_position_ticks"] = body.start_position_ticks
    if body.media_source_id:
        payload["media_source_id"] = body.media_source_id
    if body.audio_stream_index is not None:
        payload["audio_stream_index"] = body.audio_stream_index
    if body.subtitle_stream_index is not None:
        payload["subtitle_stream_index"] = body.subtitle_stream_index
    if body.start_index is not None:
        payload["start_index"] = body.start_index

    return await commands.send_device_command_by_device_id(
        device_id,
        DeviceCommandCreate(
            command="play_command",
            payload=payload,
            from_device_id=body.from_device_id,
        ),
        current_user,
        session,
    )
