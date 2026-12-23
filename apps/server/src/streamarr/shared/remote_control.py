"""Shared REST and WebSocket contract for remote playback commands."""

from __future__ import annotations

import uuid
from typing import Annotated, Literal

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
    "playback_options",
    "receive_playback",
    "play_game",
    "park_game",
    "game_media",
    "game_input",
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


class PlaybackOptions(BaseModel, extra="forbid"):
    """Provider-independent options shared by remote clients and personal tools."""

    audio_track: int | None = Field(default=None, ge=0, le=999, strict=True)
    subtitle_track: int | None = Field(default=None, ge=-1, le=999, strict=True)
    shuffle: bool | None = Field(default=None, strict=True)
    repeat: Literal["off", "one", "all"] | None = None
    sleep_minutes: int | None = Field(default=None, ge=0, le=720, strict=True)

    @model_validator(mode="after")
    def check_player(self) -> PlaybackOptions:
        video = self.audio_track is not None or self.subtitle_track is not None
        audio = (
            self.shuffle is not None
            or self.repeat is not None
            or self.sleep_minutes is not None
        )
        if video == audio:
            raise ValueError("Provide either audio player or video player settings")
        return self


class ReceivePlayback(BaseModel, extra="forbid"):
    source_device_id: str = Field(min_length=1, max_length=255)
    media_guid: uuid.UUID


GameResolution = Annotated[
    str,
    Field(
        pattern=r"^(auto|side-by-side|[1-9][0-9]{2,3}x[1-9][0-9]{2,3})$",
        description="Use auto for the target display or a value from my_devices.game_resolutions.",
    ),
]


class PlayGame(BaseModel, extra="forbid"):
    media_guid: uuid.UUID
    session_id: str | None = Field(default=None, min_length=1, max_length=160)
    resolution: GameResolution | None = None
    replace_media_id: uuid.UUID | None = None


class ParkGame(BaseModel, extra="forbid"):
    session_id: str = Field(min_length=1, max_length=160)
    media_guid: uuid.UUID


GameButtonName = Literal[
    "A",
    "B",
    "X",
    "Y",
    "LB",
    "RB",
    "LT",
    "RT",
    "View",
    "Menu",
    "L3",
    "R3",
    "Up",
    "Down",
    "Left",
    "Right",
    "Xbox",
]
GameButtons = Annotated[list[GameButtonName], Field(min_length=1, max_length=4)]
InputDuration = Annotated[int, Field(ge=50, le=300, strict=True)]
StickAxis = Annotated[float, Field(ge=-1, le=1, strict=True, allow_inf_nan=False)]


class StickPosition(BaseModel, extra="forbid"):
    x: StickAxis = Field(default=0, description="Left -1 to right +1")
    y: StickAxis = Field(default=0, description="Up -1 to down +1")

    @model_validator(mode="after")
    def displaced(self):
        if self.x == 0 and self.y == 0:
            raise ValueError("Provide a nonzero stick direction.")
        return self


class GameInput(ParkGame):
    buttons: GameButtons | None = None
    left_stick: StickPosition | None = None
    right_stick: StickPosition | None = None
    duration_ms: InputDuration = 120

    @model_validator(mode="after")
    def valid_controls(self):
        if not (self.buttons or self.left_stick or self.right_stick):
            raise ValueError("Choose buttons or a stick direction.")
        if self.buttons:
            keys = set(self.buttons)
            if (
                len(keys) != len(self.buttons)
                or {"Up", "Down"} <= keys
                or {"Left", "Right"} <= keys
            ):
                raise ValueError("Choose distinct, compatible buttons.")
        return self


class GameMedia(ParkGame):
    action: Literal[
        "play", "pause", "resume", "seek", "next", "previous", "stop", "volume"
    ]
    item_guid: uuid.UUID | None = None
    position: int | None = Field(default=None, ge=0, le=864000, strict=True)
    level: float | None = Field(default=None, ge=0, le=1, allow_inf_nan=False)

    @model_validator(mode="after")
    def check_action(self) -> GameMedia:
        if (
            (self.action == "play") != (self.item_guid is not None)
            or (self.action == "seek") != (self.position is not None)
            or (self.action == "volume") != (self.level is not None)
        ):
            raise ValueError("Invalid game media parameters")
        return self


PLAYER_ACTIONS = {
    "playback_options": PlaybackOptions,
    "receive_playback": ReceivePlayback,
    "play_game": PlayGame,
    "park_game": ParkGame,
    "game_media": GameMedia,
    "game_input": GameInput,
}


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
