import json
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.infrastructure.messaging import websocket
from streamarr.infrastructure.messaging.websocket import (
    RemoteControlError,
)
from streamarr.modules.admin.schemas.activity_log import (
    ActivityLogCreate,
)
from streamarr.modules.admin.services.activity_log import ActivityLogService
from streamarr.modules.devices.models.device import Device
from streamarr.modules.devices.schemas.device import (
    DeviceCommandCreate,
    DeviceCommandResponse,
    DeviceSessionPlayQueueCreate,
)
from streamarr.modules.devices.services.access import (
    get_controllable_device,
)
from streamarr.modules.devices.services.device import DeviceService
from streamarr.modules.users.models.user import User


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


async def send_device_command(
    device_guid: UUID,
    command_data: DeviceCommandCreate,
    current_user: User,
    session: AsyncSession,
):
    """Send a remote-control command to a connected device."""
    device = await get_controllable_device(
        DeviceService(session), device_guid, current_user
    )
    return await _dispatch(device, command_data, current_user, session)


async def _dispatch(
    device: Device,
    command_data: DeviceCommandCreate,
    current_user: User,
    session: AsyncSession,
):
    if not device.is_active:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Device is inactive",
        )

    manager = websocket.get_websocket_manager()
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


async def send_device_command_by_device_id(
    device_id: str,
    command_data: DeviceCommandCreate,
    current_user: User,
    session: AsyncSession,
):
    """Send a remote-control command by stable client device_id."""
    service = DeviceService(session)
    device = await service.get_by_device_id(current_user.guid, device_id)
    if not device:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Device not found",
        )
    return await _dispatch(device, command_data, current_user, session)


async def send_device_session_play_queue(
    device_id: str,
    body: DeviceSessionPlayQueueCreate,
    current_user: User,
    session: AsyncSession,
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
