"""Unified media schemas for all content types."""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_serializer

from streamarr.modules.media.models.media import AvailabilityStatus, MediaType
from streamarr.modules.media.schemas.person import MediaCastRead
from streamarr.modules.transcoding.formats import display_quality
from streamarr.shared.schemas import BaseSchema, PaginatedResponse

# ==================== Genre Schema ====================


class GenreRead(BaseSchema):
    """Schema for reading genres."""

    id: int
    name: str


# ==================== Platform Schema ====================


class PlatformRead(BaseSchema):
    """Schema for reading platforms."""

    id: int
    name: str
    logo_url: str | None = None
    experimental: bool = False


# ==================== External ID Schemas ====================


class MediaExternalIdRead(BaseSchema):
    """Schema for reading external IDs."""

    guid: uuid.UUID
    provider: str
    external_id: str
    created_at: datetime


class MediaExternalLinkRead(BaseSchema):
    """Schema for normalized provider links derived from external IDs."""

    provider: str
    provider_id: str
    display_name: str
    url: str


# ==================== Media File Schemas ====================


class MediaFileBase(BaseSchema):
    """Base schema for media files."""

    file_path: str
    file_name: str | None = None
    file_size: int | None = None
    duration: float | None = None
    width: int | None = None
    height: int | None = None
    codec: str | None = None
    bitrate: int | None = None
    quality: str | None = None
    format: str | None = None
    probe_data: str | None = None


class MediaFileRead(MediaFileBase):
    """Schema for reading media files."""

    guid: uuid.UUID
    media_item_guid: uuid.UUID
    created_at: datetime
    updated_at: datetime
    imported_at: datetime | None = None

    @field_serializer("quality")
    def serialize_quality(self, quality: str | None) -> str | None:
        return display_quality(quality, self.height, self.width)


# ==================== Media Release Schemas ====================


class MediaReleaseLinkRead(BaseSchema):
    """Schema for reading release links."""

    guid: uuid.UUID
    link: str
    link_type: str
    created_at: datetime


class MediaReleaseBase(BaseSchema):
    """Base schema for media releases."""

    title: str
    size: int | None = None
    quality: str | None = None
    score: int = 0
    release_metadata: dict | None = None


class MediaReleaseCreate(MediaReleaseBase):
    """Schema for creating media releases."""

    media_item_guid: uuid.UUID
    indexer_guid: uuid.UUID | None = None
    publish_date: datetime | None = None


class MediaReleaseRead(MediaReleaseBase):
    """Schema for reading media releases."""

    guid: uuid.UUID
    media_item_guid: uuid.UUID
    indexer_guid: uuid.UUID | None = None
    blacklisted_reason: str | None = None
    created_at: datetime
    publish_date: datetime | None = None
    links: list[MediaReleaseLinkRead] = []


# ==================== Media Item Schemas ====================


class MediaItemBase(BaseSchema):
    """Base schema for media items."""

    title: str
    original_title: str | None = None
    description: str | None = None
    tagline: str | None = None
    release_date: datetime | None = None
    poster_path: str | None = None
    backdrop_path: str | None = None
    content_rating: str | None = None
    min_age: int | None = None
    extra_data: dict | None = Field(
        None, description="Type-specific metadata payload (JSONB)"
    )


class MediaItemCreate(MediaItemBase):
    """Schema for creating media items."""

    media_type: MediaType
    parent_guid: uuid.UUID | None = None
    sequence_number: int | None = None
    availability_status: AvailabilityStatus = AvailabilityStatus.UNKNOWN


class MediaItemUpdate(BaseSchema):
    """Schema for updating media items."""

    title: str | None = None
    original_title: str | None = None
    description: str | None = None
    tagline: str | None = None
    release_date: datetime | None = None
    poster_path: str | None = None
    backdrop_path: str | None = None
    availability_status: AvailabilityStatus | None = None
    sequence_number: int | None = None
    extra_data: dict | None = None


class MediaItemSummary(BaseSchema):
    """Lightweight schema for media items in lists, search results, and cards."""

    guid: uuid.UUID
    media_type: MediaType
    title: str
    original_title: str | None = None
    poster_path: str | None = None
    backdrop_path: str | None = None
    release_date: datetime | None = None
    availability_status: AvailabilityStatus
    content_rating: str | None = None
    min_age: int | None = None
    genres: list[GenreRead] = []
    platforms: list[PlatformRead] = []


class UnimportedMovie(BaseSchema):
    """A provider entry has no local GUID or confirmed playback source."""

    tmdb_id: int
    title: str
    poster_path: str | None = None
    release_date: datetime | None = None
    media_type: Literal["MOVIES"] = "MOVIES"
    availability_status: Literal["unknown"] = "unknown"


class MovieCollection(BaseSchema):
    name: str | None = None
    parts: list[MediaItemSummary | UnimportedMovie] = Field(default_factory=list)


class ArtistTrack(MediaItemBase):
    """Locally playable song. No file paths or release links are exposed."""

    guid: uuid.UUID
    media_type: MediaType
    parent_guid: uuid.UUID
    availability_status: AvailabilityStatus


class ListeningTrack(ArtistTrack):
    """A local track with the navigable album and artist for the shared player."""

    artist_guid: uuid.UUID
    artist: str
    album_title: str
    sequence_number: int | None = None


class ArtistTopTracks(BaseSchema):
    source: Literal["listenbrainz", "personal"]
    tracks: list[ArtistTrack]


class MediaItemRead(MediaItemBase):
    """Schema for reading media items."""

    playback_denial: str | None = None
    may_request_access: bool = False

    guid: uuid.UUID
    media_type: MediaType
    parent_guid: uuid.UUID | None = None
    sequence_number: int | None = None
    availability_status: AvailabilityStatus
    created_at: datetime
    updated_at: datetime
    last_searched_at: datetime | None = None
    last_metadata_updated_at: datetime | None = None

    # Computed field: count of child items (episodes, tracks, etc.)
    children_count: int = 0

    # Optional relationships (loaded on demand)
    files: list[MediaFileRead] = []
    releases: list[MediaReleaseRead] = []
    external_ids: list[MediaExternalIdRead] = []
    genres: list[GenreRead] = []
    platforms: list[PlatformRead] = []


class MediaItemWithChildren(MediaItemRead):
    """Schema for media items with child items (e.g., show with seasons)."""

    children: list["MediaItemRead"] = []


class GameEditionRead(BaseSchema):
    guid: uuid.UUID
    title: str
    installed: bool


class MediaItemDetail(MediaItemRead):
    """Detailed media item schema with all relationships."""

    metadata_translation_status: Literal["pending", "failed"] | None = None
    game_editions: list[GameEditionRead] = Field(default_factory=list)
    is_audiobook: bool = False
    files: list[MediaFileRead] = []
    releases: list[MediaReleaseRead] = []
    external_ids: list[MediaExternalIdRead] = []
    external_links: list[MediaExternalLinkRead] = []
    cast: list[MediaCastRead] = []

    # Episode-specific fields (populated from parent hierarchy)
    show_title: str | None = None
    season_number: int | None = None
    episode_number: int | None = None


# ==================== Hierarchy Schemas ====================


class SeasonWithEpisodes(BaseSchema):
    """Schema for a season with its episodes."""

    season: MediaItemRead
    episodes: list[MediaItemRead] = []


class ShowWithHierarchy(BaseSchema):
    """Schema for a show with complete hierarchy."""

    show: MediaItemRead
    seasons: list[SeasonWithEpisodes] = []


class AlbumWithTracks(BaseSchema):
    """Schema for an album with its tracks."""

    album: MediaItemRead
    tracks: list[MediaItemRead] = []


# Pagination envelopes — generic shape lives in schemas/base.py


class PaginatedMediaSummaryResponse(PaginatedResponse[MediaItemSummary]):
    pass


class PaginatedMediaReleasesResponse(PaginatedResponse[MediaReleaseRead]):
    pass


# ==================== Search & Filter ====================


class MediaSearchResponse(BaseModel):
    """Search response for media items."""

    results: list[MediaItemSummary]
    total: int


# Update forward references
MediaItemWithChildren.model_rebuild()
