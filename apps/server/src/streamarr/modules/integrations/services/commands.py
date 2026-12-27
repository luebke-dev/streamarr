"""Validate the subset of ordinary device commands delegated to connected apps."""

from typing import TypeGuard, get_args
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, Field, StrictBool, ValidationError

from streamarr.modules.devices.schemas.device import DeviceCommandCreate
from streamarr.modules.integrations.services import devices, games
from streamarr.modules.integrations.services.access import Account
from streamarr.shared.remote_control import PlaybackOptions, PlayGame


class _Selection(BaseModel, extra="forbid"):
    item_ids: list[UUID] = Field(default_factory=list, max_length=1)
    playlist_guid: UUID | None = None
    play_command: devices.QueueMode = "play_now"
    keep_queue: StrictBool = False
    start_index: int | None = Field(default=None, ge=0, strict=True)


class _Transfer(BaseModel, extra="forbid"):
    source_device_guid: UUID
    media_guid: UUID


class _Control(BaseModel, extra="forbid"):
    position: devices.Seconds | None = None
    seconds: devices.Seconds | None = None
    level: devices.Volume | None = None


def _is_player_action(command: str) -> TypeGuard[devices.Action]:
    return command in get_args(devices.Action)


async def _dispatch(account: Account, device: UUID, body: DeviceCommandCreate):
    command, payload = body.command, body.payload
    if body.from_device_id is not None:
        raise HTTPException(422, "A connected app has no sender device")
    if command == "play_game":
        launch = PlayGame.model_validate(payload)
        if launch.replace_media_id is not None:
            raise HTTPException(422, "The server determines the current title")
        return await games.play_game(
            account,
            device,
            launch.media_guid,
            launch.session_id,
            launch.resolution or "auto",
        )
    if command == "play_command":
        selection = _Selection.model_validate(payload)
        return await devices.play_on_device(
            account,
            device,
            selection.item_ids[0] if selection.item_ids else None,
            selection.playlist_guid,
            mode=selection.play_command,
            keep_queue=selection.keep_queue,
            queue_slot=selection.start_index,
        )
    if command == "receive_playback":
        transfer = _Transfer.model_validate(payload)
        return await devices.transfer_playback(
            account, transfer.source_device_guid, device, expected=transfer.media_guid
        )
    if command == "playback_options":
        options = PlaybackOptions.model_validate(payload)
        return await devices.playback_options(account, device, options)
    if not _is_player_action(command):
        raise HTTPException(403, "Command unavailable to connected apps")
    controls = _Control.model_validate(payload)
    if (controls.position is not None) != (command == "seek") or (
        controls.seconds is not None
        and command not in {"skip_forward", "skip_backward"}
    ):
        raise HTTPException(422, "Invalid command parameters")
    return await devices.control_playback(
        account,
        device,
        command,
        controls.position if command == "seek" else controls.seconds,
        controls.level,
    )


async def dispatch(account: Account, device: UUID, body: DeviceCommandCreate):
    try:
        result = await _dispatch(account, device, body)
    except ValidationError:
        raise HTTPException(422, "Invalid command parameters") from None
    return {"command": body.command, "status": result["status"]}
