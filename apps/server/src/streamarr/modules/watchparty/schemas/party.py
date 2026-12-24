"""Schemas for watch party API."""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from streamarr.modules.watchparty.models.party import SESSION_CODE_LENGTH, GameMode


class PartyController(BaseModel, extra="forbid"):
    """Bind the action to the game the user actually sees."""

    game_session_id: str = Field(pattern=r"^[a-f0-9]{16}$")
    action: Literal["claim", "unclaim", "pass"]
    target: uuid.UUID | None = None

    @model_validator(mode="after")
    def check_target(self):
        if (self.action == "pass") != (self.target is not None):
            raise ValueError("Only a handover needs a recipient")
        return self


# Request schemas
class WatchPartyCreate(BaseModel):
    """Schema for creating a new watch party."""

    name: str | None = None
    allow_control: bool = False
    game_mode: GameMode = "single"
    media_id: uuid.UUID | None = None
    media_type: Literal["movie", "episode", "game"] | None = None


class WatchPartyJoin(BaseModel, extra="forbid"):
    """Choose one method. A code is never proof of access to a different party."""

    party_id: uuid.UUID | None = None
    party_code: str | None = Field(
        default=None,
        pattern=rf"^(?:[A-Za-z0-9]{{6}}|[A-Za-z0-9]{{{SESSION_CODE_LENGTH}}})$",
    )

    @model_validator(mode="after")
    def one_method(self):
        if (self.party_id is None) == (self.party_code is None):
            raise ValueError("Provide either party_id or party_code")
        return self


class WatchPartyUpdate(BaseModel):
    """Schema for updating watch party settings."""

    name: str | None = None
    allow_control: bool | None = None
    game_mode: GameMode | None = None
    media_id: uuid.UUID | None = None
    media_type: Literal["movie", "episode", "game"] | None = None


class PlaybackSync(BaseModel):
    """Schema for synchronizing playback state."""

    current_time: float = Field(ge=0)
    is_playing: bool
    playback_rate: float = Field(default=1.0, ge=0.25, le=2.0)


# Response schemas
class WatchPartyMemberResponse(BaseModel):
    """Schema for watch party member information."""

    guid: uuid.UUID
    user_id: uuid.UUID
    username: str  # From User model
    controller: int | None = Field(default=None, ge=1, le=4)
    watching: bool = False
    is_host: bool
    is_connected: bool
    last_position: float | None
    last_heartbeat: datetime
    joined_at: datetime


class WatchPartyResponse(BaseModel):
    """Schema for watch party information."""

    guid: uuid.UUID
    party_code: str
    name: str | None
    owner_id: uuid.UUID
    media_id: uuid.UUID | None
    media_type: str | None
    game_session_id: str | None = None
    game_mode: GameMode = "single"
    game_host_id: uuid.UUID | None = None
    controllers_available: int | None = Field(default=None, ge=0, le=3)
    media_title: str | None
    current_time: float
    adjusted_current_time: float | None = None
    is_playing: bool
    playback_rate: float
    last_sync_at: datetime
    is_active: bool
    allow_control: bool
    created_at: datetime
    expires_at: datetime
    members: list[WatchPartyMemberResponse] = []


class WatchPartyListResponse(BaseModel):
    """Discovery never returns a transferable invitation or a roster."""

    guid: uuid.UUID
    name: str | None
    owner_name: str
    media_title: str | None
    media_type: str | None = None
    member_count: int
    is_owner: bool
    is_member: bool
    created_at: datetime


class WatchPartyDirectory(BaseModel):
    friends_only: bool
    parties: list[WatchPartyListResponse]


class WatchPartyAdminResponse(BaseModel):
    """Schema for admin listing of watch parties."""

    guid: uuid.UUID
    party_code: str
    name: str | None
    owner_name: str
    media_title: str | None
    member_count: int
    connected_count: int
    is_active: bool
    allow_control: bool
    created_at: datetime
    expires_at: datetime
