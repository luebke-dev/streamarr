import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Literal

from streamarr.modules.media.schemas.person import MediaItemBrief
from streamarr.modules.playback.schemas.activity import PlaybackSample
from streamarr.shared.schemas import BaseSchema, PaginatedResponse

if TYPE_CHECKING:
    from streamarr.modules.media.schemas.media import MediaItemRead


class ViewingHistoryBase(BaseSchema):
    content_type: str
    progress_seconds: int = 0
    duration_seconds: int | None = None
    progress_percentage: float = 0.0
    is_completed: bool = False


class ViewingHistoryCreate(BaseSchema):
    telemetry: PlaybackSample | None = None
    event_name: Literal[
        "start", "progress", "resume", "seek", "pause", "stop", "finish"
    ] = "progress"
    playback_id: uuid.UUID | None = None
    from_start: bool = False
    content_type: str
    content_guid: uuid.UUID | None = None  # Universal: works for any media type
    movie_guid: uuid.UUID | None = None
    episode_guid: uuid.UUID | None = None
    song_guid: uuid.UUID | None = None
    progress_seconds: int = 0
    duration_seconds: int | None = None
    progress_percentage: float | None = None  # For books: direct percentage
    extra_data: str | None = None  # For books: JSON with CFI position


class ViewingHistoryUpdate(BaseSchema):
    progress_seconds: int | None = None
    duration_seconds: int | None = None


class ViewingHistoryRead(ViewingHistoryBase):
    guid: uuid.UUID
    user_guid: uuid.UUID
    movie_guid: uuid.UUID | None = None
    episode_guid: uuid.UUID | None = None
    song_guid: uuid.UUID | None = None
    playlist_guid: uuid.UUID | None = None
    playlist_index: int | None = None
    created_at: datetime
    updated_at: datetime
    last_watched_at: datetime


class ViewingHistoryWithContent(ViewingHistoryRead):
    play_number: int = 1
    play_count: int = 1
    reading_cfi: str | None = None
    reading_marks: list[dict[str, str]] | None = None
    media_item: "MediaItemRead | None" = None
    show_title: str | None = None
    show_guid: uuid.UUID | None = None
    season_number: int | None = None
    episode_number: int | None = None


class ContinueWatchingItem(BaseSchema):
    guid: uuid.UUID
    content_type: str
    movie_guid: uuid.UUID | None = None
    episode_guid: uuid.UUID | None = None
    song_guid: uuid.UUID | None = None
    music_context: MediaItemBrief | None = None
    playlist_guid: uuid.UUID | None = None
    playlist_index: int | None = None
    progress_seconds: int
    duration_seconds: int | None
    progress_percentage: float
    last_watched_at: datetime
    media_item: "MediaItemRead | None" = None
    show_title: str | None = None
    show_guid: uuid.UUID | None = None
    season_number: int | None = None
    episode_number: int | None = None


class UserViewingStats(BaseSchema):
    total_watched: int
    total_movies_watched: int
    total_episodes_watched: int
    total_watch_time_seconds: int
    total_watch_time_hours: float
    completed_content: int
    in_progress_content: int


class RecentlyWatchedItem(BaseSchema):
    guid: uuid.UUID
    content_type: str
    movie_guid: uuid.UUID | None = None
    episode_guid: uuid.UUID | None = None
    playlist_guid: uuid.UUID | None = None
    playlist_index: int | None = None
    progress_seconds: int
    duration_seconds: int | None
    progress_percentage: float
    is_completed: bool
    last_watched_at: datetime
    media_item: "MediaItemRead | None" = None
    show_title: str | None = None
    show_guid: uuid.UUID | None = None
    season_number: int | None = None
    episode_number: int | None = None


class PaginatedViewingHistoryResponse(PaginatedResponse[ViewingHistoryWithContent]):
    pass


class PaginatedContinueWatchingResponse(PaginatedResponse[ContinueWatchingItem]):
    pass


class PaginatedRecentlyWatchedResponse(PaginatedResponse[RecentlyWatchedItem]):
    pass
