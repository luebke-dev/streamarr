"""Device API Endpoints for managing user devices"""

import json
import logging
import math
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.core.database import get_db_session
from streamarr.infrastructure.messaging.websocket import (
    RemoteControlError,
    get_websocket_manager,
)
from streamarr.modules.admin.schemas.activity_log import (
    ActivityLogCreate,
    ActivityLogRead,
)
from streamarr.modules.admin.services.activity_log import ActivityLogService
from streamarr.modules.auth.security.dependencies import (
    get_current_superuser,
    get_current_user,
)
from streamarr.modules.devices.models.device import Device
from streamarr.modules.devices.routes.access import (
    _can_control_device,
    _get_controllable_device,
)
from streamarr.modules.devices.schemas.device import (
    DeviceActiveSessionRead,
    DeviceActiveSessionsResponse,
    DeviceAdminListResponse,
    DeviceCapabilitiesResponse,
    DeviceCapabilitiesUpdate,
    DeviceCommandCreate,
    DeviceCommandHistoryResponse,
    DeviceCommandResponse,
    DeviceListResponse,
    DeviceNowPlayingRead,
    DeviceRead,
    DeviceReadWithUser,
    DeviceSessionContractResponse,
    DeviceSessionMessageCreate,
    DeviceSessionPlayCommandCreate,
    DeviceSessionPlayMediaCreate,
    DeviceSessionPlayQueueCreate,
    DeviceSessionQueueState,
    DeviceSessionUserAdd,
    DeviceSessionUserRead,
    DeviceSessionUsersResponse,
    DeviceUpdate,
)
from streamarr.modules.devices.services.device import DeviceService
from streamarr.modules.media.models.media import MediaFile, MediaItem, MediaType
from streamarr.modules.users.models.user import User
from streamarr.modules.users.services.permission import PermissionService

logger = logging.getLogger(__name__)

router = APIRouter()


@router.get("/me", response_model=DeviceListResponse)
async def get_my_devices(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
):
    """Get all devices for the current user"""
    service = DeviceService(session)
    skip = (page - 1) * page_size

    devices = await service.get_by_user(current_user.guid, skip=skip, limit=page_size)
    total = await service.count_by_user(current_user.guid)

    # Enrich devices with WebSocket connection status
    manager = get_websocket_manager()
    connected_ids = manager.get_connected_device_ids_for_user(str(current_user.guid))

    items = [service.enrich_device_read(d, connected_ids) for d in devices]

    return DeviceListResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get("/me/{device_guid}", response_model=DeviceRead)
async def get_my_device(
    device_guid: UUID,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
):
    """Get a specific device for the current user"""
    service = DeviceService(session)
    device = await service.get_by_id(device_guid)

    if not device or device.user_id != current_user.guid:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Device not found",
        )

    return DeviceRead.model_validate(device)


@router.put("/me/{device_guid}", response_model=DeviceRead)
async def update_my_device(
    device_guid: UUID,
    update_data: DeviceUpdate,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
):
    """Update a device (e.g., set a custom name)"""
    service = DeviceService(session)
    device = await service.get_by_id(device_guid)

    if not device or device.user_id != current_user.guid:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Device not found",
        )

    # Regular users cannot set is_trusted
    updated = await service.update_device(
        device_guid,
        name=update_data.name,
    )
    logger.info("User %s updated device %s", current_user.guid, device_guid)

    return DeviceRead.model_validate(updated)


@router.delete("/me/{device_guid}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_my_device(
    device_guid: UUID,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
):
    """Remove a device from the user's account"""
    service = DeviceService(session)
    device = await service.get_by_id(device_guid)

    if not device or device.user_id != current_user.guid:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Device not found",
        )

    await service.deactivate_device(device_guid)
    logger.info("User %s deleted device %s", current_user.guid, device_guid)


def _device_capabilities_payload(device) -> DeviceCapabilitiesResponse:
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


@router.get("/me/{device_guid}/capabilities", response_model=DeviceCapabilitiesResponse)
async def get_my_device_capabilities(
    device_guid: UUID,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
):
    """Get client capabilities registered for one of the current user's devices."""
    service = DeviceService(session)
    device = await service.get_by_id(device_guid)
    if not device or device.user_id != current_user.guid:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Device not found",
        )
    return _device_capabilities_payload(device)


@router.put("/me/{device_guid}/capabilities", response_model=DeviceCapabilitiesResponse)
async def update_my_device_capabilities(
    device_guid: UUID,
    capabilities: DeviceCapabilitiesUpdate,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
):
    """Register client capabilities for one of the current user's devices."""
    service = DeviceService(session)
    device = await service.get_by_id(device_guid)
    if not device or device.user_id != current_user.guid:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Device not found",
        )

    device_info = (
        dict(device.device_info) if isinstance(device.device_info, dict) else {}
    )
    device_info["capabilities"] = capabilities.model_dump()
    device.device_info = device_info
    await session.commit()
    await session.refresh(device)

    await ActivityLogService(session).create(
        ActivityLogCreate(
            event_type="session.capabilities",
            message=f"Updated capabilities for device {device.device_id}",
            entity_type="device",
            entity_guid=device.guid,
            extra_data=json.dumps(
                {
                    "device_id": device.device_id,
                    "supported_commands": capabilities.supported_commands,
                    "supports_play_queue": capabilities.supports_play_queue,
                    "app_name": capabilities.app_name,
                    "app_version": capabilities.app_version,
                },
                sort_keys=True,
            ),
        ),
        actor_guid=current_user.guid,
    )

    return _device_capabilities_payload(device)


def _get_session_user_ids(device) -> list[str]:
    device_info = (
        dict(device.device_info) if isinstance(device.device_info, dict) else {}
    )
    raw_ids = device_info.get("session_user_ids", [])
    if not isinstance(raw_ids, list):
        return []
    return [str(user_id) for user_id in raw_ids if user_id]


def _session_user_read(user: User) -> DeviceSessionUserRead:
    name = f"{user.first_name} {user.last_name}".strip() or user.email
    return DeviceSessionUserRead(guid=user.guid, email=user.email, name=name)


def _user_display_name(user: User | None) -> str | None:
    if not user:
        return None
    return f"{user.first_name} {user.last_name}".strip() or user.email


async def _active_session_read(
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


async def _active_sessions_response(
    session: AsyncSession,
    *,
    user_id: UUID | None = None,
) -> DeviceActiveSessionsResponse:
    manager = get_websocket_manager()
    raw_sessions = manager.get_active_device_sessions(
        str(user_id) if user_id else None,
    )
    items = []
    for raw_session in raw_sessions:
        active_session = await _active_session_read(session, raw_session)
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


def _now_playing_for_device(device: Device) -> DeviceNowPlayingRead | None:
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


def _queue_state_for_device(device: Device) -> DeviceSessionQueueState:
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
        shuffle=raw_queue.get("shuffle")
        if isinstance(raw_queue.get("shuffle"), bool)
        else None,
        updated_at=device.updated_at,
    )


async def _active_session_for_device(
    session: AsyncSession,
    *,
    user_guid: UUID,
    device_id: str,
) -> DeviceActiveSessionRead | None:
    manager = get_websocket_manager()
    for raw_session in manager.get_active_device_sessions(str(user_guid)):
        if raw_session.get("device_id") != device_id:
            continue
        return await _active_session_read(session, raw_session)
    return None


async def _device_session_contract_response(
    session: AsyncSession,
    *,
    device: Device,
) -> DeviceSessionContractResponse:
    service = DeviceService(session)
    entries, _ = await ActivityLogService(session).list(
        skip=0,
        limit=10,
        event_type="session.command",
        entity_type="device",
        entity_guid=device.guid,
    )
    manager = get_websocket_manager()
    connected_ids = manager.get_connected_device_ids_for_user(str(device.user_id))

    return DeviceSessionContractResponse(
        device=service.enrich_device_read(device, connected_ids),
        active_session=await _active_session_for_device(
            session,
            user_guid=device.user_id,
            device_id=device.device_id,
        ),
        capabilities=_device_capabilities_payload(device),
        now_playing=_now_playing_for_device(device),
        queue_state=_queue_state_for_device(device),
        recent_commands=[ActivityLogRead.model_validate(entry) for entry in entries],
    )


async def _log_device_command(
    session: AsyncSession,
    *,
    actor: User,
    device_guid: UUID,
    device_id: str,
    command: str,
    payload: dict,
    status_value: str,
    message: str,
):
    await ActivityLogService(session).create(
        ActivityLogCreate(
            event_type="session.command",
            severity="info" if status_value == "sent" else "warning",
            message=message,
            entity_type="device",
            entity_guid=device_guid,
            extra_data=json.dumps(
                {
                    "device_id": device_id,
                    "command": command,
                    "payload": payload,
                    "status": status_value,
                },
                sort_keys=True,
            ),
        ),
        actor_guid=actor.guid,
    )


async def _log_session_user_change(
    session: AsyncSession,
    *,
    actor: User,
    device,
    target_user: User,
    action: str,
):
    await ActivityLogService(session).create(
        ActivityLogCreate(
            event_type=f"session.user_{action}",
            message=f"{'Added' if action == 'add' else 'Removed'} session user {target_user.email} on device {device.device_id}",
            entity_type="device",
            entity_guid=device.guid,
            extra_data=json.dumps(
                {
                    "device_id": device.device_id,
                    "target_user_guid": str(target_user.guid),
                    "target_user_email": target_user.email,
                    "action": action,
                },
                sort_keys=True,
            ),
        ),
        actor_guid=actor.guid,
    )


@router.get("/{device_guid}/session-users", response_model=DeviceSessionUsersResponse)
async def list_device_session_users(
    device_guid: UUID,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
):
    """List users explicitly attached to a device session."""
    service = DeviceService(session)
    device = await _get_controllable_device(service, device_guid, current_user)
    users = []
    for user_id in _get_session_user_ids(device):
        try:
            user_guid = UUID(user_id)
        except ValueError:
            continue
        user = await session.get(User, user_guid)
        if user and user.is_active:
            users.append(_session_user_read(user))
    return DeviceSessionUsersResponse(items=users, total=len(users))


@router.post("/{device_guid}/session-users", response_model=DeviceSessionUsersResponse)
async def add_device_session_user(
    device_guid: UUID,
    body: DeviceSessionUserAdd,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
):
    """Attach a user to a device session."""
    service = DeviceService(session)
    device = await _get_controllable_device(service, device_guid, current_user)
    target_user = await session.get(User, body.user_guid)
    if not target_user or not target_user.is_active:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
        )

    device_info = (
        dict(device.device_info) if isinstance(device.device_info, dict) else {}
    )
    session_user_ids = _get_session_user_ids(device)
    target_id = str(target_user.guid)
    if target_id not in session_user_ids:
        session_user_ids.append(target_id)
    device_info["session_user_ids"] = session_user_ids
    device.device_info = device_info
    await session.commit()
    await session.refresh(device)
    await _log_session_user_change(
        session,
        actor=current_user,
        device=device,
        target_user=target_user,
        action="add",
    )
    return await list_device_session_users(device_guid, current_user, session)


@router.delete(
    "/{device_guid}/session-users/{user_guid}",
    response_model=DeviceSessionUsersResponse,
)
async def remove_device_session_user(
    device_guid: UUID,
    user_guid: UUID,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
):
    """Detach a user from a device session."""
    service = DeviceService(session)
    device = await _get_controllable_device(service, device_guid, current_user)
    target_user = await session.get(User, user_guid)
    if not target_user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
        )

    device_info = (
        dict(device.device_info) if isinstance(device.device_info, dict) else {}
    )
    device_info["session_user_ids"] = [
        value for value in _get_session_user_ids(device) if value != str(user_guid)
    ]
    device.device_info = device_info
    await session.commit()
    await session.refresh(device)
    await _log_session_user_change(
        session,
        actor=current_user,
        device=device,
        target_user=target_user,
        action="remove",
    )
    return await list_device_session_users(device_guid, current_user, session)


@router.post("/{device_guid}/commands", response_model=DeviceCommandResponse)
async def send_device_command(
    device_guid: UUID,
    command_data: DeviceCommandCreate,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
):
    """Send a remote-control command to a connected device."""
    service = DeviceService(session)
    device = await service.get_by_id(device_guid)

    if not device or not _can_control_device(current_user, device):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Device not found",
        )
    if not device.is_active:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Device is inactive",
        )

    manager = get_websocket_manager()
    try:
        result = await manager.send_remote_control_command(
            user_id=str(device.user_id),
            target_device_id=device.device_id,
            command=command_data.command,
            payload=command_data.payload,
            from_device_id=command_data.from_device_id,
            actor_user_id=str(current_user.guid),
        )
    except RemoteControlError as e:
        message = str(e)
        await _log_device_command(
            session,
            actor=current_user,
            device_guid=device.guid,
            device_id=device.device_id,
            command=command_data.command,
            payload=command_data.payload,
            status_value="failed",
            message=f"Remote command {command_data.command} failed for {device.device_id}: {message}",
        )
        if "Rate limit" in message:
            error_status = status.HTTP_429_TOO_MANY_REQUESTS
        elif "not connected" in message:
            error_status = status.HTTP_409_CONFLICT
        else:
            error_status = status.HTTP_422_UNPROCESSABLE_CONTENT
        raise HTTPException(status_code=error_status, detail=message) from e

    await _log_device_command(
        session,
        actor=current_user,
        device_guid=device.guid,
        device_id=device.device_id,
        command=command_data.command,
        payload=command_data.payload,
        status_value="sent",
        message=f"Remote command {command_data.command} sent to {device.device_id}",
    )

    return DeviceCommandResponse(**result)


@router.get(
    "/sessions/active/me",
    response_model=DeviceActiveSessionsResponse,
)
async def list_my_active_device_sessions(
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
):
    """List live client sessions for the current user."""
    return await _active_sessions_response(session, user_id=current_user.guid)


@router.get(
    "/sessions/active",
    response_model=DeviceActiveSessionsResponse,
)
async def list_active_device_sessions(
    current_user: User = Depends(get_current_superuser),
    session: AsyncSession = Depends(get_db_session),
):
    """List all live client sessions."""
    return await _active_sessions_response(session)


def _video_scene(path: str, position: int) -> bytes | None:
    """Read one cell from the existing 10x10 seek preview, never launch an encoder."""
    from io import BytesIO

    from PIL import Image

    from streamarr.modules.playback.services import trickplay

    sheet, cell = divmod(max(position, 0) // 10, 100)
    try:
        # ffmpeg's image2 sequence starts at one. Use the actual tile size
        # since the generator preserves the aspect ratio of each video.
        sprite = trickplay.cache_dir(path) / f"sprite_{sheet + 1:03d}.webp"
        with Image.open(sprite, formats=["WEBP"]) as image:
            if image.width > 6400 or image.height > 6400:
                return None
            w, h = image.width // 10, image.height // 10
            if not w or not h or image.width % 10 or image.height % 10:
                return None
            y, x = divmod(cell, 10)
            frame = image.crop((x * w, y * h, (x + 1) * w, (y + 1) * h))
            out = BytesIO()
            frame.convert("RGB").save(out, "JPEG", quality=88)
            return out.getvalue()
    except (OSError, ValueError, Image.DecompressionBombError):
        return None


@router.get("/by-id/{device_id}/scene/{media_guid}")
async def get_device_video_scene(
    device_id: str,
    media_guid: UUID,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
):
    """Only the account's current movie or episode, at the device-reported position."""
    device = await DeviceService(session).get_by_device_id(current_user.guid, device_id)
    if not device or not device.is_active or device.current_media_guid != media_guid:
        raise HTTPException(status_code=404, detail="Playback not found")
    return await _current_video_scene(
        session, current_user, media_guid, device.current_playback_position or 0
    )


@router.get("/game/{session_id}/scene/{media_guid}")
async def get_companion_video_scene(
    session_id: str,
    media_guid: UUID,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
):
    """Use the game owner's latest PiP heartbeat, independently of primary playback."""
    from streamarr.modules.gaming.services import lightrays

    record = await lightrays.get_session_record(session_id)
    if not record or record["user_id"] != str(current_user.guid):
        raise HTTPException(status_code=404, detail="Playback not found")
    context = await lightrays.get_session_context(session_id)
    media = context.get("media") or {}
    if (
        media.get("guid") != str(media_guid)
        or media.get("kind") not in ("movie", "episode")
        or not lightrays.active_companion(media, context.get("media_age_seconds", -1))
    ):
        raise HTTPException(status_code=404, detail="Playback not found")
    return await _current_video_scene(
        session, current_user, media_guid, int(media["position"])
    )


async def _current_video_scene(
    session: AsyncSession, user: User, media_guid: UUID, position: int
):
    from streamarr.modules.media.services.media_access import require_media_play_access

    item = await session.get(MediaItem, media_guid)
    if not item or item.media_type not in (MediaType.MOVIES, MediaType.EPISODES):
        raise HTTPException(status_code=404, detail="Playback not found")
    permissions = await PermissionService(session).resolve_user_permissions(user.guid)
    require_media_play_access(user, permissions, item)
    return await video_scene_response(session, media_guid, position)


async def video_scene_response(session: AsyncSession, media_guid: UUID, position: int):
    """Render a frame after the caller has verified the playback and permissions."""
    import asyncio

    from fastapi import Response

    paths = (
        await session.scalars(
            select(MediaFile.file_path)
            .where(MediaFile.media_item_guid == media_guid)
            .limit(2)
        )
    ).all()
    # Do not guess the edition when two different cuts are available.
    headers = {"Cache-Control": "private, no-store"}
    if len(paths) == 1:
        frame = await asyncio.to_thread(_video_scene, paths[0], position)
        if frame:
            return Response(frame, media_type="image/jpeg", headers=headers)
    return Response(status_code=204, headers=headers)


@router.post("/by-id/{device_id}/commands", response_model=DeviceCommandResponse)
async def send_device_command_by_device_id(
    device_id: str,
    command_data: DeviceCommandCreate,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
):
    """Send a remote-control command by stable client device_id."""
    service = DeviceService(session)
    device = await service.get_by_device_id(current_user.guid, device_id)
    if not device:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Device not found",
        )
    return await send_device_command(
        device.guid,
        command_data,
        current_user,
        session,
    )


@router.get(
    "/by-id/{device_id}/session",
    response_model=DeviceSessionContractResponse,
)
async def get_device_session_contract(
    device_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
):
    """Return the native session contract for one of the current user's devices."""
    service = DeviceService(session)
    device = await service.get_by_device_id(current_user.guid, device_id)
    if not device:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Device not found",
        )

    return await _device_session_contract_response(
        session,
        device=device,
    )


@router.get(
    "/{device_guid}/session",
    response_model=DeviceSessionContractResponse,
)
async def get_device_session_contract_by_guid(
    device_guid: UUID,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
):
    """Return the native session contract for a controllable device."""
    service = DeviceService(session)
    device = await service.get_by_id(device_guid)
    if not device or not _can_control_device(current_user, device):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Device not found",
        )

    return await _device_session_contract_response(
        session,
        device=device,
    )


@router.post("/by-id/{device_id}/message", response_model=DeviceCommandResponse)
async def send_device_session_message(
    device_id: str,
    body: DeviceSessionMessageCreate,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
):
    """Send a display message to one of the current user's active device sessions."""
    payload = {"text": body.text}
    if body.title:
        payload["title"] = body.title
    if body.timeout_seconds is not None:
        payload["timeout_seconds"] = body.timeout_seconds
    return await send_device_command_by_device_id(
        device_id,
        DeviceCommandCreate(
            command="message",
            payload=payload,
            from_device_id=body.from_device_id,
        ),
        current_user,
        session,
    )


@router.post("/by-id/{device_id}/play-media", response_model=DeviceCommandResponse)
async def send_device_session_play_media(
    device_id: str,
    body: DeviceSessionPlayMediaCreate,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
):
    """Ask one of the current user's active device sessions to play media."""
    payload = {"media_guid": str(body.media_guid)}
    if body.media_type:
        payload["media_type"] = body.media_type
    if body.media_title:
        payload["media_title"] = body.media_title
    if body.file_guid:
        payload["file_guid"] = str(body.file_guid)
    return await send_device_command_by_device_id(
        device_id,
        DeviceCommandCreate(
            command="play_media",
            payload=payload,
            from_device_id=body.from_device_id,
        ),
        current_user,
        session,
    )


@router.post("/by-id/{device_id}/play-queue", response_model=DeviceCommandResponse)
async def send_device_session_play_queue(
    device_id: str,
    body: DeviceSessionPlayQueueCreate,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
):
    """Ask one of the current user's active device sessions to play a queue."""
    if body.start_index >= len(body.items):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="start_index is outside the queue",
        )
    payload = {
        "items": [
            item.model_dump(mode="json", exclude_none=True) for item in body.items
        ],
        "start_index": body.start_index,
    }
    if body.start_position_seconds is not None:
        payload["start_position_seconds"] = body.start_position_seconds
    return await send_device_command_by_device_id(
        device_id,
        DeviceCommandCreate(
            command="play_queue",
            payload=payload,
            from_device_id=body.from_device_id,
        ),
        current_user,
        session,
    )


@router.post("/by-id/{device_id}/playing", response_model=DeviceCommandResponse)
async def send_device_session_play_command(
    device_id: str,
    body: DeviceSessionPlayCommandCreate,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
):
    """Send a play instruction to one of the current user's sessions."""
    if body.start_index is not None and body.start_index >= len(body.item_ids):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="start_index is outside the item list",
        )

    start_position_seconds = body.start_position_seconds
    if start_position_seconds is None and body.start_position_ticks is not None:
        start_position_seconds = body.start_position_ticks // 10_000_000

    payload = {
        "item_ids": [str(item_id) for item_id in body.item_ids],
        "play_command": body.play_command,
    }
    if body.media_type:
        payload["media_type"] = body.media_type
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

    return await send_device_command_by_device_id(
        device_id,
        DeviceCommandCreate(
            command="play_command",
            payload=payload,
            from_device_id=body.from_device_id,
        ),
        current_user,
        session,
    )


@router.get("/{device_guid}/commands", response_model=DeviceCommandHistoryResponse)
async def get_device_command_history(
    device_guid: UUID,
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
):
    """Return recent remote-control command attempts for a device."""
    service = DeviceService(session)
    device = await service.get_by_id(device_guid)

    if not device or not _can_control_device(current_user, device):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Device not found",
        )

    skip = (page - 1) * per_page
    entries, total = await ActivityLogService(session).list(
        skip=skip,
        limit=per_page,
        event_type="session.command",
        entity_type="device",
        entity_guid=device.guid,
    )
    return DeviceCommandHistoryResponse(
        items=[ActivityLogRead.model_validate(entry) for entry in entries],
        total=total,
        page=page,
        per_page=per_page,
        total_pages=math.ceil(total / per_page) if total > 0 else 1,
    )


# Admin endpoints
@router.get("", response_model=DeviceAdminListResponse)
async def list_all_devices(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    search: str | None = Query(None),
    include_inactive: bool = Query(False),
    current_user: User = Depends(get_current_superuser),
    session: AsyncSession = Depends(get_db_session),
):
    """List all devices (admin only)"""
    service = DeviceService(session)
    skip = (page - 1) * page_size

    devices, total = await service.get_all(
        skip=skip,
        limit=page_size,
        search=search,
        include_inactive=include_inactive,
    )

    manager = get_websocket_manager()
    connected_ids = manager.get_all_connected_device_ids()

    items = [
        service.enrich_device_read_with_user(device, connected_ids)
        for device in devices
    ]

    return DeviceAdminListResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get("/{device_guid}", response_model=DeviceReadWithUser)
async def get_device(
    device_guid: UUID,
    current_user: User = Depends(get_current_superuser),
    session: AsyncSession = Depends(get_db_session),
):
    """Get a specific device (admin only)"""
    service = DeviceService(session)
    device = await service.get_by_id(device_guid)

    if not device:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Device not found",
        )

    return service.enrich_device_read_with_user(device, set())


@router.put("/{device_guid}", response_model=DeviceReadWithUser)
async def admin_update_device(
    device_guid: UUID,
    update_data: DeviceUpdate,
    current_user: User = Depends(get_current_superuser),
    session: AsyncSession = Depends(get_db_session),
):
    """Update a device (admin only - can set is_trusted)"""
    service = DeviceService(session)
    device = await service.get_by_id(device_guid)

    if not device:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Device not found",
        )

    updated = await service.update_device(
        device_guid,
        name=update_data.name,
        is_trusted=update_data.is_trusted,
    )
    logger.info("Admin %s updated device %s", current_user.guid, device_guid)

    return service.enrich_device_read_with_user(updated, set())


@router.delete("/{device_guid}", status_code=status.HTTP_204_NO_CONTENT)
async def admin_delete_device(
    device_guid: UUID,
    permanent: bool = Query(False),
    current_user: User = Depends(get_current_superuser),
    session: AsyncSession = Depends(get_db_session),
):
    """Delete a device (admin only)"""
    service = DeviceService(session)
    device = await service.get_by_id(device_guid)

    if not device:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Device not found",
        )

    if permanent:
        await service.delete_device(device_guid)
    else:
        await service.deactivate_device(device_guid)
    logger.info(
        "Admin %s deleted device %s (permanent=%s)",
        current_user.guid,
        device_guid,
        permanent,
    )


@router.get("/user/{user_guid}", response_model=DeviceListResponse)
async def get_user_devices(
    user_guid: UUID,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    include_inactive: bool = Query(False),
    current_user: User = Depends(get_current_superuser),
    session: AsyncSession = Depends(get_db_session),
):
    """Get all devices for a specific user (admin only)"""
    # 404 when the user doesn't exist instead of returning an empty list — an
    # admin asking for a non-existent user wants a clear signal, not silence.
    target_user = await session.get(User, user_guid)
    if target_user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="User not found"
        )

    service = DeviceService(session)
    skip = (page - 1) * page_size

    devices = await service.get_by_user(
        user_guid,
        skip=skip,
        limit=page_size,
        include_inactive=include_inactive,
    )
    total = await service.count_by_user(user_guid, active_only=not include_inactive)

    return DeviceListResponse(
        items=[DeviceRead.model_validate(d) for d in devices],
        total=total,
        page=page,
        page_size=page_size,
    )
