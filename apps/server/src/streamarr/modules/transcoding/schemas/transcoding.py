"""Schemas for transcoding sessions."""

from datetime import UTC, datetime
from uuid import UUID

from pydantic import BaseModel, Field


class RunnerContext[ID: (UUID, str)](BaseModel):
    """Public job and track selection, retained when restarting on another host."""

    session_id: str
    user_guid: ID | None = None
    user_name: str | None = None
    content_type: str  # "movie", "episode", "music"
    content_id: ID
    content_title: str | None = None
    container_id: str | None = None
    runtime_type: str = "coordinator"
    video_codec: str | None = "h264"
    audio_codec: str | None = "aac"
    video_bitrate: str | None = None
    audio_bitrate: str | None = "128k"
    resolution: str | None = None
    source_size: tuple[int, int] | None = None
    start_position: float | None = None
    # Read older Redis sessions until they expire during an upgrade.
    job_name: str | None = None
    job_namespace: str | None = None
    runner_id: str | None = None
    gpu: str | None = None
    audio_only: bool = False
    audio_stream_index: int | None = None
    subtitle_stream_index: int | None = None
    burn_subtitles: bool = False


class TranscodingSessionCreate(RunnerContext[UUID]):
    """Input for registering an accepted job."""

    input_path: str | None = None
    hdr_source: bool = False
    dolby_vision_profile: int | None = Field(default=None, ge=0, le=127)


class TranscodingSession(RunnerContext[str]):
    """Redis state also carries the runner's restart parameters."""

    input_path: str | None = None
    hdr_source: bool = False
    dolby_vision_profile: int | None = Field(default=None, ge=0, le=127)
    started_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    last_accessed_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    is_active: bool = True
    status: str = "active"  # active, restarting, failed, completed
    retry_count: int = 0
    last_retry_at: datetime | None = None

    def to_redis_dict(self) -> dict:
        """Convert to dict for Redis storage."""
        return self.model_dump(mode="json")

    @classmethod
    def from_redis_dict(cls, data: dict) -> "TranscodingSession":
        """Create from Redis dict."""
        return cls.model_validate(data)


class TranscodingSessionRead(RunnerContext[str]):
    """Playback status with no source paths or private retry information."""

    started_at: datetime
    last_accessed_at: datetime
    is_active: bool
    status: str | None = None  # active, restarting, failed
    container_status: str | None = None  # running, exited, not_found
    transcode_progress: float | None = None  # 0.0-1.0 progress
    transcoded_segments: int | None = None
    total_segments: int | None = None
    duration_seconds: float | None = None

    @classmethod
    def from_session(cls, session: TranscodingSession) -> "TranscodingSessionRead":
        return cls(
            **session.model_dump(include=set(cls.model_fields)),
            duration_seconds=(datetime.now(UTC) - session.started_at).total_seconds(),
        )


class TranscodingSessionsResponse(BaseModel):
    """Response schema for listing transcoding sessions."""

    sessions: list[TranscodingSessionRead]
    total: int
    active_count: int
