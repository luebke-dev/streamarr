import json
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from fastapi import HTTPException, Request, status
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


@dataclass(frozen=True, slots=True)
class CommandOrigin:
    """Audit the authenticated sender separately from the reply address."""

    channel: Literal[
        "unknown", "remote", "android_media", "admin", "integration", "mcp"
    ] = "unknown"
    login_device: str | None = None

    @classmethod
    def from_request(cls, request: Request, *, admin: bool = False) -> "CommandOrigin":
        login = getattr(request.state, "login_device", None)
        if admin:
            return cls("admin", login)
        if not login:
            return cls()
        # A surface is a client-reported hint, never a device identity or permission.
        if request.headers.get("X-Streamarr-Control") == "android-media":
            return cls("android_media", login)
        return cls("remote", login)

    async def details(
        self, session: AsyncSession, actor: User, target: Device | None = None
    ) -> dict[str, str]:
        # The target's owner can also open the command history. Never expose a
        # different account's device to them.
        if target is not None and actor.guid != target.user_id:
            return {"channel": "admin"}
        if not self.login_device:
            return {"channel": self.channel}
        source = await DeviceService(session).get_by_device_id(
            actor.guid, self.login_device
        )
        if not source or not source.is_active:
            return {"channel": "unknown"}
        channel = self.channel
        if (
            channel == "android_media"
            and "android" not in (source.platform or "").lower()
        ):
            channel = "remote"
        return {
            "channel": channel,
            "device_guid": str(source.guid),
            "name": source.name or source.platform or "",
        }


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
    origin: dict[str, str],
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
                    "origin": origin,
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
    *,
    origin: CommandOrigin = CommandOrigin(),
):
    """Send a remote-control command to a connected device."""
    device = await get_controllable_device(
        DeviceService(session), device_guid, current_user
    )
    return await _dispatch(device, command_data, current_user, session, origin)


async def _dispatch(
    device: Device,
    command_data: DeviceCommandCreate,
    current_user: User,
    session: AsyncSession,
    origin: CommandOrigin,
):
    if not device.is_active:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Device is inactive",
        )

    expected = command_data.payload.get("expected_media_guid")
    if command_data.command in {"pause", "stop"} and expected is not None:
        if not device.is_playing or str(device.current_media_guid) != expected:
            raise HTTPException(409, detail="Playback changed")

    details = await origin.details(session, current_user, device)
    manager = websocket.get_websocket_manager()
    try:
        result = await manager.send_remote_control_command(
            user_id=str(device.user_id),
            target_device_id=device.device_id,
            command=command_data.command,
            payload=command_data.payload,
            from_device_id=command_data.from_device_id,
            actor_user_id=str(current_user.guid),
            source_device_id=origin.login_device,
            source_channel=details["channel"],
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
            origin=details,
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
        origin=details,
        message=f"Remote command {command_data.command} sent to {device.device_id}",
    )

    return DeviceCommandResponse(**result)


async def send_device_command_by_device_id(
    device_id: str,
    command_data: DeviceCommandCreate,
    current_user: User,
    session: AsyncSession,
    *,
    origin: CommandOrigin = CommandOrigin(),
):
    """Send a remote-control command by stable client device_id."""
    service = DeviceService(session)
    device = await service.get_by_device_id(current_user.guid, device_id)
    if not device:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Device not found",
        )
    return await _dispatch(device, command_data, current_user, session, origin)


async def send_device_session_play_queue(
    device_id: str,
    body: DeviceSessionPlayQueueCreate,
    current_user: User,
    session: AsyncSession,
    *,
    origin: CommandOrigin = CommandOrigin(),
):
    """Ask one of the current user's active device sessions to play a queue."""
    return await send_device_command_by_device_id(
        device_id,
        DeviceCommandCreate(
            command="play_queue",
            payload=body.wire_payload(),
            from_device_id=body.from_device_id,
        ),
        current_user,
        session,
        origin=origin,
    )
