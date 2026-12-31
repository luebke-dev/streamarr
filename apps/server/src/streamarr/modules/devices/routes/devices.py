"""Device API Endpoints for managing user devices"""

import json
import logging
import math
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.api.clients import (
    ActivityCaller,
    DeviceCommander,
    check_command,
    limited,
)
from streamarr.core.database import get_db_session
from streamarr.infrastructure.messaging import websocket
from streamarr.modules.admin.schemas.activity_log import (
    ActivityLogCreate,
    ActivityLogRead,
)
from streamarr.modules.admin.services.activity_log import ActivityLogService
from streamarr.modules.artwork.schemas.overlay import PreviewSurface
from streamarr.modules.auth.security.dependencies import (
    get_current_superuser,
    get_current_user,
)
from streamarr.modules.devices.models.device import Device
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
    DeviceRead,
    DeviceReadWithUser,
    DeviceSessionContractResponse,
    DeviceSessionMessageCreate,
    DeviceSessionPlayCommandCreate,
    DeviceSessionPlayMediaCreate,
    DeviceSessionPlayQueueCreate,
    DeviceSessionUserAdd,
    DeviceSessionUserRead,
    DeviceSessionUsersResponse,
    DeviceUpdate,
)
from streamarr.modules.devices.services import commands
from streamarr.modules.devices.services import sessions as player_sessions
from streamarr.modules.devices.services.access import (
    get_controllable_device,
)
from streamarr.modules.devices.services.device import DeviceService
from streamarr.modules.devices.services.sessions import (
    active_session_read,
    active_sessions_response,
    device_capabilities_payload,
    now_playing_for_device,
    queue_state_for_device,
)
from streamarr.modules.integrations.services import commands as delegated_commands
from streamarr.modules.integrations.services import devices as players
from streamarr.modules.media.models.media import MediaItem, MediaType
from streamarr.modules.playback.services.scene_preview import video_scene_response
from streamarr.modules.users.models.user import User
from streamarr.modules.users.services.permission import PermissionService

logger = logging.getLogger(__name__)

router = APIRouter()


@router.get("/me", response_model=DeviceListResponse)
async def get_my_devices(
    caller: ActivityCaller,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    session: AsyncSession = Depends(get_db_session),
):
    """Get all devices for the current user."""
    rows = await player_sessions.get_my_devices(page, page_size, caller.user, session)
    if caller.client:
        return limited(await players.player_page(caller.client, rows))
    return rows


@router.get("/me/{device_guid}", response_model=DeviceRead)
async def get_my_device(
    device_guid: UUID,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
):
    """Get a specific device for the current user"""
    return await player_sessions.get_my_device(device_guid, current_user, session)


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
    return device_capabilities_payload(device)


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

    return device_capabilities_payload(device)


def _get_session_user_ids(device) -> list[str]:
    device_info = (
        dict(device.device_info) if isinstance(device.device_info, dict) else {}
    )
    raw_ids = device_info.get("session_user_ids", [])
    if not isinstance(raw_ids, list):
        return []
    return [str(user_id) for user_id in raw_ids if user_id]


def _session_user_read(user: User) -> DeviceSessionUserRead:
    name = player_sessions.session_display_name(user)
    return DeviceSessionUserRead(guid=user.guid, email=user.email, name=name)


async def _active_session_for_device(
    session: AsyncSession,
    device: Device,
) -> DeviceActiveSessionRead | None:
    manager = websocket.get_websocket_manager()
    for raw in manager.get_active_device_sessions(str(device.user_id)):
        if raw.get("device_id") == device.device_id:
            owner = await session.get(User, device.user_id)
            return active_session_read(raw, device.user_id, owner, device)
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
    manager = websocket.get_websocket_manager()
    connected_ids = manager.get_connected_device_ids_for_user(str(device.user_id))

    return DeviceSessionContractResponse(
        device=service.enrich_device_read(device, connected_ids),
        active_session=await _active_session_for_device(session, device),
        capabilities=device_capabilities_payload(device),
        now_playing=now_playing_for_device(device),
        queue_state=queue_state_for_device(device),
        recent_commands=[ActivityLogRead.model_validate(entry) for entry in entries],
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
    device = await get_controllable_device(service, device_guid, current_user)
    return await _session_users(session, device)


async def _session_users(
    session: AsyncSession, device: Device
) -> DeviceSessionUsersResponse:
    ids = []
    for value in _get_session_user_ids(device):
        try:
            ids.append(UUID(value))
        except ValueError:
            continue
    if not ids:
        return DeviceSessionUsersResponse(items=[], total=0)
    rows = await session.scalars(
        select(User).where(User.guid.in_(ids), User.is_active.is_(True))
    )
    by_id = {user.guid: _session_user_read(user) for user in rows}
    users = [by_id[guid] for guid in ids if guid in by_id]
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
    device = await get_controllable_device(service, device_guid, current_user)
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
    return await _session_users(session, device)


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
    device = await get_controllable_device(service, device_guid, current_user)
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
    return await _session_users(session, device)


@router.post("/{device_guid}/commands", response_model=DeviceCommandResponse)
async def send_device_command(
    device_guid: UUID,
    command_data: DeviceCommandCreate,
    caller: DeviceCommander,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
):
    """Send a remote-control command to a connected device."""
    if caller.client:
        await check_command(
            request, caller.client, game=command_data.command == "play_game"
        )
        return limited(
            await delegated_commands.dispatch(caller.client, device_guid, command_data)
        )
    return await commands.send_device_command(
        device_guid,
        command_data,
        caller.user,
        session,
        origin=commands.CommandOrigin.from_request(request),
    )


@router.get(
    "/sessions/active/me",
    response_model=DeviceActiveSessionsResponse,
)
async def list_my_active_device_sessions(
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
):
    """List live client sessions for the current user."""
    return await player_sessions.list_my_active_device_sessions(current_user, session)


@router.get(
    "/sessions/active",
    response_model=DeviceActiveSessionsResponse,
)
async def list_active_device_sessions(
    current_user: User = Depends(get_current_superuser),
    session: AsyncSession = Depends(get_db_session),
):
    """List all live client sessions."""
    return await active_sessions_response(session)


@router.get("/by-id/{device_id}/scene/{media_guid}")
async def get_device_video_scene(
    request: Request,
    device_id: str,
    media_guid: UUID,
    surface: PreviewSurface = "card",
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
):
    """Only the account's current movie or episode, at the device-reported position."""
    device = await DeviceService(session).get_by_device_id(current_user.guid, device_id)
    if not device or not device.is_active or device.current_media_guid != media_guid:
        raise HTTPException(status_code=404, detail="Playback not found")
    return await _current_video_scene(
        request,
        surface,
        session,
        current_user,
        media_guid,
        device.current_playback_position or 0,
    )


@router.get("/game/{session_id}/scene/{media_guid}")
async def get_companion_video_scene(
    request: Request,
    session_id: str,
    media_guid: UUID,
    surface: PreviewSurface = "card",
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
):
    """Use the game owner's latest PiP heartbeat, independently of primary playback."""
    media = await _owned_companion(session_id, media_guid, current_user)
    if media.get("kind") not in ("movie", "episode"):
        raise HTTPException(status_code=404, detail="Playback not found")
    return await _current_video_scene(
        request, surface, session, current_user, media_guid, int(media["position"])
    )


async def _owned_companion(session_id: str, media_guid: UUID, user: User) -> dict:
    from streamarr.modules.gaming.services import coordinator

    record = await coordinator.get_session_record(session_id)
    if not record or record["user_id"] != str(user.guid):
        raise HTTPException(status_code=404, detail="Playback not found")
    context = await coordinator.get_session_context(session_id)
    media = context.get("media") or {}
    if media.get("guid") != str(media_guid) or not coordinator.active_companion(
        media, context.get("media_age_seconds", -1)
    ):
        raise HTTPException(status_code=404, detail="Playback not found")
    return media


@router.delete("/game/{session_id}/companion/{playback_id}", status_code=204)
async def stop_my_companion(
    session_id: str,
    playback_id: UUID,
    media_guid: UUID,
    current_user: User = Depends(get_current_user),
):
    """Stop only this playback on the listening game client, even after a device switch."""
    from streamarr.modules.gaming.services.coordinator import request_companion_stop

    media = await _owned_companion(session_id, media_guid, current_user)
    if media.get("playback_id") != str(playback_id):
        raise HTTPException(409, detail="Companion playback changed")
    await request_companion_stop(session_id, str(playback_id), str(media_guid))


async def _current_video_scene(
    request: Request,
    surface: PreviewSurface,
    session: AsyncSession,
    user: User,
    media_guid: UUID,
    position: int,
):
    from streamarr.modules.media.services.media_access import require_media_play_access

    item = await session.get(MediaItem, media_guid)
    if not item or item.media_type not in (MediaType.MOVIES, MediaType.EPISODES):
        raise HTTPException(status_code=404, detail="Playback not found")
    permissions = await PermissionService(session).resolve_user_permissions(user.guid)
    require_media_play_access(user, permissions, item)
    return await video_scene_response(
        session,
        media_guid,
        position,
        surface=surface,
        via_link=request.headers.get("x-streamarr-remote") == "1",
    )


@router.post("/by-id/{device_id}/commands", response_model=DeviceCommandResponse)
async def send_device_command_by_device_id(
    request: Request,
    device_id: str,
    command_data: DeviceCommandCreate,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
):
    """Send a remote-control command by stable client device_id."""
    return await commands.send_device_command_by_device_id(
        device_id,
        command_data,
        current_user,
        session,
        origin=commands.CommandOrigin.from_request(request),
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
    device = await get_controllable_device(
        DeviceService(session), device_guid, current_user
    )

    return await _device_session_contract_response(
        session,
        device=device,
    )


@router.post("/by-id/{device_id}/message", response_model=DeviceCommandResponse)
async def send_device_session_message(
    request: Request,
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
    return await commands.send_device_command_by_device_id(
        device_id,
        DeviceCommandCreate(
            command="message",
            payload=payload,
            from_device_id=body.from_device_id,
        ),
        current_user,
        session,
        origin=commands.CommandOrigin.from_request(request),
    )


@router.post("/by-id/{device_id}/play-media", response_model=DeviceCommandResponse)
async def send_device_session_play_media(
    request: Request,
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
    return await commands.send_device_command_by_device_id(
        device_id,
        DeviceCommandCreate(
            command="play_media",
            payload=payload,
            from_device_id=body.from_device_id,
        ),
        current_user,
        session,
        origin=commands.CommandOrigin.from_request(request),
    )


@router.post("/by-id/{device_id}/play-queue", response_model=DeviceCommandResponse)
async def send_device_session_play_queue(
    request: Request,
    device_id: str,
    body: DeviceSessionPlayQueueCreate,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
):
    """Ask one of the current user's active device sessions to play a queue."""
    return await commands.send_device_session_play_queue(
        device_id,
        body,
        current_user,
        session,
        origin=commands.CommandOrigin.from_request(request),
    )


@router.post("/by-id/{device_id}/playing", response_model=DeviceCommandResponse)
async def send_device_session_play_command(
    request: Request,
    device_id: str,
    body: DeviceSessionPlayCommandCreate,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
):
    """Send a play instruction to one of the current user's sessions."""
    return await player_sessions.send_device_session_play_command(
        device_id,
        body,
        current_user,
        session,
        origin=commands.CommandOrigin.from_request(request),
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
    device = await get_controllable_device(
        DeviceService(session), device_guid, current_user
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

    manager = websocket.get_websocket_manager()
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
