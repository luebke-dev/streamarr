"""Shared REST and WebSocket contract for remote playback commands."""

from __future__ import annotations

import uuid
from typing import Literal

from pydantic import BaseModel, Field, model_validator

RemoteControlCommand = Literal[
    "play",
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
    "play_media",
    "play_command",
    "play_queue",
    "message",
    "browse",
]

DeviceSessionPlayCommand = Literal[
    "play_now",
    "play_next",
    "play_last",
    "play_instant_mix",
    "play_shuffle",
]


MAX_PLAY_QUEUE_ITEMS = 500
MAX_PLAY_MEDIA_TITLE = 200


class DeviceSessionPlayQueueItem(BaseModel):
    """One item in a remote play queue command."""

    media_guid: uuid.UUID
    media_type: str | None = Field(default=None, max_length=50)
    media_title: str | None = Field(default=None, max_length=MAX_PLAY_MEDIA_TITLE)
    file_guid: uuid.UUID | None = None


class DeviceSessionPlayQueueCreate(BaseModel):
    """Ordered playback queue request for a connected device session."""

    items: list[DeviceSessionPlayQueueItem] = Field(
        min_length=1, max_length=MAX_PLAY_QUEUE_ITEMS
    )
    start_index: int = Field(default=0, ge=0)
    start_position_seconds: int | None = Field(default=None, ge=0)
    from_device_id: str | None = Field(default=None, max_length=255)

    @model_validator(mode="after")
    def validate_start_index(self) -> DeviceSessionPlayQueueCreate:
        if self.start_index >= len(self.items):
            raise ValueError("start_index is outside the queue")
        return self

    def wire_payload(self) -> dict:
        # Only the authenticated transport sets sender identity.
        return self.model_dump(
            mode="json", exclude_none=True, exclude={"from_device_id"}
        )
