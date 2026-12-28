import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from streamarr.modules.users.schemas.library_rules import (
    AccountRules,
    AgeLimit,
    RuleSource,
    TimeStatus,
)
from streamarr.shared.schemas import BaseSchema


# Group Schemas
class GroupBase(AccountRules):
    """Base group schema with common fields"""

    name: str = Field(..., min_length=1, max_length=100)
    description: str | None = None
    is_active: bool = True
    mcp_enabled: bool = True

    # Library Access
    allowed_libraries: list[str] = Field(default_factory=list)

    # Streaming
    max_concurrent_streams: int = Field(default=1, ge=0)
    max_game_streams: int = Field(default=0, ge=0)

    # Download Limits (rate limiting)
    offline_download_limit: int | None = None
    offline_download_period_minutes: int = 1440  # Default: per day

    # Automation Limits (rate limiting)
    prefetch_limit: int | None = None
    prefetch_period_minutes: int = 1440  # Default: per day
    on_demand_fetch_limit: int | None = None
    on_demand_fetch_period_minutes: int = 1440  # Default: per day

    # Quality
    max_video_quality: Literal["sd", "hd", "fhd", "uhd"] | None = "uhd"
    max_audio_quality: Literal["lossy", "lossless"] | None = "lossless"

    # Indexer Limits (flexible time periods)
    indexer_api_requests_limit: int | None = None
    indexer_api_requests_period_minutes: int = 60  # Default: per hour
    indexer_downloads_limit: int | None = None
    indexer_downloads_period_minutes: int = 1440  # Default: per day

    # Playback Limits (rate limiting)
    playback_limit: int | None = None
    playback_period_minutes: int = 1440  # Default: per day

    # Transcoding
    max_concurrent_transcodings: int = Field(default=1, ge=0)

    # Favorites
    favorites_permanent: bool = False


class _GroupWrite(BaseModel):
    @field_validator(
        "offline_download_period_minutes",
        "prefetch_period_minutes",
        "on_demand_fetch_period_minutes",
        "indexer_api_requests_period_minutes",
        "indexer_downloads_period_minutes",
        "playback_period_minutes",
        check_fields=False,
    )
    @classmethod
    def positive_period(cls, value):
        if value is None or value < 1:
            raise ValueError("Rate periods must be at least one minute")
        return value


class GroupCreate(GroupBase, _GroupWrite):
    """Schema for creating a new group"""

    pass


class GroupUpdate(_GroupWrite, AccountRules):
    """Schema for updating a group (all fields optional)"""

    name: str | None = Field(None, min_length=1, max_length=100)
    description: str | None = None
    is_active: bool | None = None
    mcp_enabled: bool | None = None
    allowed_libraries: list[str] | None = None
    max_concurrent_streams: int | None = Field(None, ge=0)
    max_game_streams: int | None = Field(None, ge=0)
    offline_download_limit: int | None = None
    offline_download_period_minutes: int | None = None
    prefetch_limit: int | None = None
    prefetch_period_minutes: int | None = None
    on_demand_fetch_limit: int | None = None
    on_demand_fetch_period_minutes: int | None = None
    max_video_quality: Literal["sd", "hd", "fhd", "uhd"] | None = None
    max_audio_quality: Literal["lossy", "lossless"] | None = None
    indexer_api_requests_limit: int | None = None
    indexer_api_requests_period_minutes: int | None = None
    indexer_downloads_limit: int | None = None
    indexer_downloads_period_minutes: int | None = None
    playback_limit: int | None = None
    playback_period_minutes: int | None = None
    max_concurrent_transcodings: int | None = Field(None, ge=0)
    favorites_permanent: bool | None = None


class GroupRead(GroupBase):
    """Schema for reading a group"""

    guid: uuid.UUID
    created_at: datetime
    updated_at: datetime
    member_count: int = 0  # Number of users in this group

    model_config = ConfigDict(from_attributes=True)


class GroupWithMembers(GroupRead):
    """Group with list of member user IDs"""

    member_ids: list[uuid.UUID] = Field(default_factory=list)


# User-Group Assignment Schemas
class UserGroupAssignment(BaseModel):
    """Schema for assigning users to groups"""

    user_id: uuid.UUID
    group_id: uuid.UUID


class BulkUserGroupAssignment(BaseModel):
    """Schema for bulk user-group assignments"""

    user_ids: list[uuid.UUID]
    group_id: uuid.UUID


class UserWithGroups(BaseSchema):
    """User with their assigned groups"""

    user_id: uuid.UUID
    email: str
    first_name: str
    last_name: str
    group_ids: list[uuid.UUID] = Field(default_factory=list)


# Permission Check Schema
class RateWindows(BaseModel):
    # The primary window keeps its familiar fields on the wire. Additional
    # periods are simultaneous constraints, never alternative allowances.
    additional_rate_limits: dict[str, list[tuple[int, int]]] = Field(
        default_factory=dict
    )


class UserPermissions(RateWindows):
    """Computed permissions for a user (merged from all groups)"""

    user_id: uuid.UUID
    allowed_libraries: list[str]
    max_concurrent_streams: int
    max_game_streams: int
    offline_download_limit: int | None
    offline_download_period_minutes: int
    prefetch_limit: int | None
    prefetch_period_minutes: int
    on_demand_fetch_limit: int | None
    on_demand_fetch_period_minutes: int
    max_video_quality: str | None
    max_audio_quality: str | None
    indexer_api_requests_limit: int | None
    indexer_api_requests_period_minutes: int
    indexer_downloads_limit: int | None
    indexer_downloads_period_minutes: int
    playback_limit: int | None
    playback_period_minutes: int
    max_concurrent_transcodings: int
    favorites_permanent: bool
    remote_access_enabled: bool
    game_launchers_enabled: bool = False
    mcp_enabled: bool = False
    access_schedules: list[dict] = Field(default_factory=list)
    access_schedule_active: bool
    group_schedules: list[list[dict]] = Field(default_factory=list, exclude=True)

    request_access: bool = False
    request_time: bool = False
    request_outside_hours: bool = False
    party_join: bool = True
    party_create: bool = True
    party_control: bool = True
    right_sources: dict[str, list[str]] = Field(default_factory=dict)
    rule_sources: list[RuleSource] = Field(default_factory=list, exclude=True)

    # Source groups
    group_names: list[str] = Field(default_factory=list)


class EffectivePermissions(RateWindows):
    """Effective permissions for a user after merging Global > Group > User-Override"""

    user_id: uuid.UUID
    allowed_libraries: list[str]
    max_concurrent_streams: int
    max_game_streams: int
    game_launchers_enabled: bool = False
    offline_download_limit: int | None
    offline_download_period_minutes: int
    prefetch_limit: int | None
    prefetch_period_minutes: int
    on_demand_fetch_limit: int | None
    on_demand_fetch_period_minutes: int
    max_video_quality: str | None
    max_audio_quality: str | None
    indexer_api_requests_limit: int | None
    indexer_api_requests_period_minutes: int
    indexer_downloads_limit: int | None
    indexer_downloads_period_minutes: int
    playback_limit: int | None
    playback_period_minutes: int
    max_concurrent_transcodings: int
    favorites_permanent: bool
    remote_access_enabled: bool
    mcp_enabled: bool = False
    access_schedules: list[dict] = Field(default_factory=list)
    access_schedule_active: bool

    parental_max_age: AgeLimit | None = None
    library_time: dict[str, TimeStatus] = Field(default_factory=dict)
    age_sources: list[dict] = Field(default_factory=list)
    library_controls: dict[str, dict] = Field(default_factory=dict)
    request_access: bool = False
    request_time: bool = False
    request_outside_hours: bool = False
    party_join: bool = True
    party_create: bool = True
    party_control: bool = True
    right_sources: dict[str, list[str]] = Field(default_factory=dict)
    server_limits: list[str] = Field(default_factory=list)
    game_platforms: dict[str, str] | None = None
    rule_sources: list[RuleSource] = Field(default_factory=list, exclude=True)
    server_age: int | None = Field(default=None, exclude=True)
    server_lists: frozenset[str] = Field(default_factory=frozenset, exclude=True)
    # Catalog decisions are request-scoped. Never disclose blocked title IDs to a player.
    stream_exception: uuid.UUID | None = Field(default=None, exclude=True)
    title_rules: dict[str, frozenset[uuid.UUID]] = Field(
        default_factory=dict, exclude=True
    )
    restricted_libraries: frozenset[str] = Field(
        default_factory=frozenset, exclude=True
    )

    # Sources
    group_names: list[str] = Field(default_factory=list)
    source: str = "global"  # 'global', 'group', 'user_override'
