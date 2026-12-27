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


def audiobook_chapter_id(media_type: object, source: object) -> uuid.UUID | None:
    """Only an audiobook can resume relative to the reported chapter file."""
    if media_type == "audiobook" and isinstance(source, str):
        try:
            return uuid.UUID(source)
        except ValueError:
            return None
    return None


class MusicQueueOptions(BaseModel, extra="forbid"):
    """Playback hints for an ordered set of songs, never file paths or URLs."""

    order: list[Annotated[int, Field(strict=True)]] | None = Field(
        default=None, max_length=MAX_PLAY_QUEUE_ITEMS
    )
    repeat: Literal["off", "one", "all"] | None = None
    radio_seed: uuid.UUID | None = None

    local_only: bool = Field(default=False, strict=True)

    def validate_order(self, count: int) -> None:
        if self.order is not None and sorted(self.order) != list(range(count)):
            raise ValueError("Shuffle must list each queue slot exactly once")


class MusicQueueSnapshot(MusicQueueOptions):
    ids: list[uuid.UUID] = Field(min_length=1, max_length=MAX_PLAY_QUEUE_ITEMS)
    index: int = Field(ge=0, strict=True)

    @model_validator(mode="after")
    def check_slots(self) -> MusicQueueSnapshot:
        if self.index >= len(self.ids):
            raise ValueError("Current queue index is out of bounds")
        self.validate_order(len(self.ids))
        return self

    def device_state(self, current: str) -> dict | None:
        if str(self.ids[self.index]) != current:
            return None
        state = {
            "items": [{"media_guid": str(guid)} for guid in self.ids],
            "current_index": self.index,
        }
        if self.repeat is not None:
            state["repeat_mode"] = self.repeat
            state["shuffle"] = self.order is not None
        if self.order is not None:
            state["order"] = self.order
        if self.radio_seed:
            state["radio_seed"] = str(self.radio_seed)
        if self.local_only:
            state["local_only"] = True
        return state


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


class PlaybackTarget(BaseModel):
    # Commands issued from a specific card must never affect a later title.
    expected_media_guid: uuid.UUID | None = None


PLAYER_ACTIONS = {
    "pause": PlaybackTarget,
    "stop": PlaybackTarget,
    "playback_options": PlaybackOptions,
    "receive_playback": ReceivePlayback,
    "play_game": PlayGame,
    "park_game": ParkGame,
    "game_media": GameMedia,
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
