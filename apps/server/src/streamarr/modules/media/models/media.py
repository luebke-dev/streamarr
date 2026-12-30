"""Unified media models for all content types."""

import uuid
from datetime import UTC, datetime
from enum import Enum, StrEnum

from sqlalchemy import (
    BigInteger,
    Column,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Table,
    UniqueConstraint,
    case,
    func,
    inspect,
    select,
    types,
)
from sqlalchemy import Enum as SQLEnum
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, column_property, mapped_column, relationship

from streamarr.core.database import Base
from streamarr.modules.gaming.models.platform import Platform
from streamarr.modules.media.models.genre import Genre

# Association table for many-to-many relationship between MediaItem and Genre
media_genre_table = Table(
    "media_genre",
    Base.metadata,
    Column(
        "media_item_guid",
        types.Uuid,
        ForeignKey("media_item.guid", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column(
        "genre_id",
        types.Integer,
        ForeignKey("genre.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column("created_at", types.DateTime(timezone=True), default=lambda: datetime.now(UTC)),
)


# Association table for many-to-many relationship between MediaItem and Platform
media_platform_table = Table(
    "media_platform",
    Base.metadata,
    Column(
        "media_item_guid",
        types.Uuid,
        ForeignKey("media_item.guid", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column(
        "platform_id",
        types.Integer,
        ForeignKey("platform.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column("created_at", types.DateTime(timezone=True), default=lambda: datetime.now(UTC)),
)


class MediaType(str, Enum):  # noqa: UP042
    """Database enum. Keep str(Enum) semantics and the order of the static library registry."""

    MOVIES = "MOVIES"
    SHOWS = "SHOWS"
    SEASONS = "SEASONS"
    EPISODES = "EPISODES"
    ARTISTS = "ARTISTS"
    ALBUMS = "ALBUMS"
    SONGS = "SONGS"
    GAMES = "GAMES"
    AUTHORS = "AUTHORS"
    BOOKS = "BOOKS"
    AUDIOBOOK_CHAPTERS = "AUDIOBOOK_CHAPTERS"
    # Historical rows remain readable after retiring personal photo libraries.
    PHOTOS = "PHOTOS"
    HOME_VIDEOS = "HOME_VIDEOS"


# Retired libraries remain readable in the database, outside the active catalog.
INDEXED_MEDIA_TYPES = tuple(
    kind for kind in MediaType if kind not in {MediaType.PHOTOS, MediaType.HOME_VIDEOS}
)


class AvailabilityStatus(StrEnum):
    """Availability status for media."""

    UNKNOWN = "unknown"
    AVAILABLE = "available"
    DOWNLOADABLE = "downloadable"


class MediaItem(Base):
    """
    Unified table for all media items (movies, shows, episodes, games, albums, books).

    This replaces separate Movie, Show, Episode, Game, Album, Track, Book tables.
    """

    __tablename__ = "media_item"

    # Columns that were removed but may still be passed by older callers/tests.
    # Accept and ignore them instead of erroring (they were already no-ops).
    _LEGACY_IGNORED_FIELDS = ("library_guid",)

    def __init__(self, **kwargs):
        """Accept legacy constructor fields without reintroducing old columns."""
        for legacy in self._LEGACY_IGNORED_FIELDS:
            kwargs.pop(legacy, None)
        for key, value in kwargs.items():
            if not hasattr(type(self), key):
                raise TypeError(
                    f"{key!r} is an invalid keyword argument for MediaItem"
                )
            setattr(self, key, value)
        if "genres" not in kwargs:
            self.genres = []
        if "platforms" not in kwargs:
            self.platforms = []

    guid: Mapped[uuid.UUID] = mapped_column(
        types.Uuid,
        primary_key=True,
        default=uuid.uuid4,
    )

    # Media type determines what kind of content this is
    media_type: Mapped[MediaType] = mapped_column(
        SQLEnum(MediaType), nullable=False, index=True
    )

    # Common metadata fields
    title: Mapped[str] = mapped_column(index=True, nullable=False)
    original_title: Mapped[str | None] = mapped_column(index=True)
    description: Mapped[str | None] = mapped_column()
    tagline: Mapped[str | None] = mapped_column()

    # Release/Air dates
    release_date: Mapped[datetime | None] = mapped_column()

    # Visual assets
    poster_path: Mapped[str | None] = mapped_column()
    backdrop_path: Mapped[str | None] = mapped_column()

    # Status tracking
    availability_status: Mapped[AvailabilityStatus] = mapped_column(
        SQLEnum(AvailabilityStatus), default=AvailabilityStatus.UNKNOWN, index=True
    )

    # Age rating: raw cert string (e.g. "FSK 16", "PG-13") + normalized minimum
    # viewer age in years. `min_age` is what the parental-control filter reads.
    content_rating: Mapped[str | None] = mapped_column()
    min_age: Mapped[int | None] = mapped_column(index=True)

    # Timestamps
    created_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(UTC))
    updated_at: Mapped[datetime] = mapped_column(
        default=lambda: datetime.now(UTC), onupdate=lambda: datetime.now(UTC)
    )
    last_searched_at: Mapped[datetime | None] = mapped_column()
    last_metadata_updated_at: Mapped[datetime | None] = mapped_column()

    # Monitoring (favorites auto-download / upgrades). An item is "monitored"
    # when it (or a favorited ancestor) should be auto-acquired and kept.
    # ``monitored_source``: "favorite", "manual", "managed" (explicit policy), or "imported".
    # ``monitored_reconciled_at``: last time the backfill/reconcile fanned out.
    monitored: Mapped[bool] = mapped_column(default=False, index=True)
    deferred_until: Mapped[datetime | None] = mapped_column(types.DateTime(timezone=True), index=True)
    monitored_source: Mapped[str | None] = mapped_column()
    monitored_reconciled_at: Mapped[datetime | None] = mapped_column()

    # Hierarchical relationships (for shows/seasons/episodes, albums/tracks)
    parent_guid: Mapped[uuid.UUID | None] = mapped_column(
        types.Uuid,
        ForeignKey("media_item.guid", ondelete="CASCADE"),
        index=True,
        nullable=True,
    )

    # Order/numbering (season number, episode number, track number, etc.)
    sequence_number: Mapped[int | None] = mapped_column(index=True)

    # Type-specific data stored as structured JSON (for extensibility).
    # E.g., for games: platforms, for music: artist info, for shows: series type,
    # for movies/shows: {"original_language": "en", "studio": ...}.
    # JSONB on PostgreSQL (queryable + GIN-indexable), JSON on SQLite (tests).
    extra_data: Mapped[dict | None] = mapped_column(
        types.JSON().with_variant(JSONB, "postgresql"), nullable=True
    )

    # Relationships
    parent = relationship("MediaItem", remote_side=[guid], foreign_keys=[parent_guid])
    files = relationship(
        "MediaFile", back_populates="media_item", cascade="all, delete-orphan"
    )
    releases = relationship(
        "MediaRelease", back_populates="media_item", cascade="all, delete-orphan"
    )
    external_ids = relationship(
        "MediaExternalId", back_populates="media_item", cascade="all, delete-orphan"
    )
    viewing_history = relationship(
        "ViewingHistory", back_populates="media_item", cascade="all, delete-orphan"
    )
    markers = relationship(
        "MediaMarker", back_populates="media_item", cascade="all, delete-orphan"
    )
    translations = relationship(
        "MediaItemTranslation", back_populates="media_item", cascade="all, delete-orphan"
    )
    genres = relationship(
        Genre, secondary=media_genre_table, backref="media_items", lazy="noload"
    )
    platforms = relationship(
        Platform, secondary=media_platform_table, backref="media_items", lazy="noload"
    )
    cast = relationship(
        "MediaCast",
        back_populates="media_item",
        cascade="all, delete-orphan",
        order_by="MediaCast.cast_order",
    )

    @property
    def duration(self) -> float | None:
        """Best-known duration from loaded media files."""
        if "files" in inspect(self).unloaded:
            return None
        durations = [
            media_file.duration
            for media_file in self.files
            if media_file.duration is not None
        ]
        return max(durations) if durations else None

    __table_args__ = (
        UniqueConstraint("guid", "media_type", name="uq_media_item_guid_type"),
        Index("ix_media_item_parent_sequence", "parent_guid", "sequence_number"),
        # Covers the most common list query: filter by media_type, sort by created_at
        Index("ix_media_item_type_created", "media_type", "created_at"),
    )


def _series_age():
    """Resolve missing child ratings, including older SHOWS → SHOWS → SHOWS trees."""
    item = MediaItem.__table__.c
    parent = MediaItem.__table__.alias()
    series = MediaItem.__table__.alias()
    ancestors = parent.outerjoin(
        series,
        (series.c.guid == parent.c.parent_guid)
        & (series.c.media_type == MediaType.SHOWS),
    )
    inherited = (
        select(func.coalesce(parent.c.min_age, series.c.min_age))
        .select_from(ancestors)
        .where(
            parent.c.guid == item.parent_guid,
            parent.c.media_type.in_((MediaType.SHOWS, MediaType.SEASONS)),
        )
        .correlate_except(parent, series)
        .scalar_subquery()
    )
    return case(
        (
            item.parent_guid.is_not(None)
            & item.min_age.is_(None)
            & item.media_type.in_((MediaType.SHOWS, MediaType.SEASONS, MediaType.EPISODES)),
            inherited,
        )
    )


# A read-only expression keeps direct reads and SQL filters in sync without
# copying a show's age to thousands of episodes or overwriting explicit ratings.
MediaItem.inherited_min_age = column_property(_series_age(), expire_on_flush=False)


class MediaExternalId(Base):
    """Unified table for external IDs (TMDB, IGDB, MusicBrainz, etc.)."""

    __tablename__ = "media_external_id"

    guid: Mapped[uuid.UUID] = mapped_column(
        types.Uuid,
        primary_key=True,
        default=uuid.uuid4,
    )

    media_item_guid: Mapped[uuid.UUID] = mapped_column(
        types.Uuid,
        index=True,
        nullable=False,
    )
    media_type: Mapped[MediaType] = mapped_column(SQLEnum(MediaType), nullable=False)

    provider: Mapped[str] = mapped_column(
        index=True, nullable=False
    )  # "tmdb", "igdb", "musicbrainz", etc.
    external_id: Mapped[str] = mapped_column(index=True, nullable=False)

    created_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(UTC))

    media_item = relationship("MediaItem", back_populates="external_ids")

    __table_args__ = (
        # A caller cannot invent a type to claim an ID that is already in use.
        ForeignKeyConstraint(
            ["media_item_guid", "media_type"],
            ["media_item.guid", "media_item.media_type"],
            name="fk_media_external_id_owner_type",
            onupdate="CASCADE",
            ondelete="CASCADE",
        ),
        UniqueConstraint(
            "provider", "external_id", "media_type",
            name="uq_media_external_id_provider_external_type",
        ),
        # TMDB has separate number spaces. Other providers keep global uniqueness.
        Index(
            "uq_media_external_id_unscoped",
            "provider",
            "external_id",
            unique=True,
            postgresql_where=provider != "tmdb",
            sqlite_where=provider != "tmdb",
        ),
    )


class MediaFile(Base):
    """
    Unified table for all media files.

    Replaces MovieFile, EpisodeFile, GameFile, AlbumFile, etc.
    """

    __tablename__ = "media_file"

    guid: Mapped[uuid.UUID] = mapped_column(
        types.Uuid,
        primary_key=True,
        default=uuid.uuid4,
    )

    # Reference to media item
    media_item_guid: Mapped[uuid.UUID] = mapped_column(
        types.Uuid,
        ForeignKey("media_item.guid", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )

    # Owning physical library. Nullable for legacy/rclone-backed files that do
    # not live below a configured library root.
    library_guid: Mapped[uuid.UUID | None] = mapped_column(
        types.Uuid,
        ForeignKey("libraries.guid", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )

    # Physical source root and stable filesystem identity used by the library
    # reconciler. ``library_root`` is deliberately stored on the file rather
    # than inferred from the current path so a configured multi-root library
    # can reconcile every mount independently and fail closed per mount.
    library_root: Mapped[str | None] = mapped_column(index=True, nullable=True)
    filesystem_device: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    filesystem_inode: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    modified_ns: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    identity_key: Mapped[str | None] = mapped_column(index=True, nullable=True)
    last_seen_scan_id: Mapped[uuid.UUID | None] = mapped_column(
        types.Uuid, index=True, nullable=True
    )

    # File location
    file_path: Mapped[str] = mapped_column(index=True, nullable=False)
    file_name: Mapped[str | None] = mapped_column()
    file_size: Mapped[int | None] = mapped_column(BigInteger)

    # Media properties
    duration: Mapped[float | None] = mapped_column()  # For video/audio
    width: Mapped[int | None] = mapped_column()  # For video
    height: Mapped[int | None] = mapped_column()  # For video
    codec: Mapped[str | None] = mapped_column()
    bitrate: Mapped[int | None] = mapped_column()

    # Stream information (stored as JSON)
    probe_data: Mapped[str | None] = mapped_column()  # JSON with all streams

    # A worker checks local favorites incrementally and resumes the same job after a restart.
    optimization: Mapped[dict | None] = mapped_column(types.JSON(none_as_null=True), nullable=True)
    optimization_due_at: Mapped[datetime | None] = mapped_column(types.DateTime(timezone=True), index=True)

    # Audio fingerprint for intro detection (fpcalc -raw output)
    chromaprint_raw: Mapped[str | None] = mapped_column(nullable=True)

    # Quality/format info
    quality: Mapped[str | None] = mapped_column(index=True)
    format: Mapped[str | None] = mapped_column()

    # Quality-profile tracking: which release this file came from and its
    # parsed ladder rank + additive score, so upgrade decisions can compare
    # the current file against a candidate without re-deriving from probe data.
    source_release_guid: Mapped[uuid.UUID | None] = mapped_column(
        types.Uuid,
        ForeignKey("media_release.guid", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    quality_rank: Mapped[int | None] = mapped_column()
    quality_score: Mapped[float | None] = mapped_column()

    # Timestamps
    created_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(UTC))
    updated_at: Mapped[datetime] = mapped_column(
        default=lambda: datetime.now(UTC), onupdate=lambda: datetime.now(UTC)
    )
    imported_at: Mapped[datetime | None] = mapped_column()

    # Relationships
    media_item = relationship("MediaItem", back_populates="files")

    __table_args__ = (
        Index("ix_media_file_library_identity", "library_guid", "identity_key"),
        # Several episodes can share a file. Legacy, unclaimed rows have no library.
        Index("uq_media_file_library_item_path", "library_guid", "media_item_guid", "file_path", unique=True),
    )


class MediaRelease(Base):
    """
    Unified table for all releases.

    Replaces MovieRelease, EpisodeRelease, GameRelease, AlbumRelease, etc.
    """

    __tablename__ = "media_release"

    guid: Mapped[uuid.UUID] = mapped_column(
        types.Uuid,
        primary_key=True,
        default=uuid.uuid4,
    )

    # Reference to media item
    media_item_guid: Mapped[uuid.UUID] = mapped_column(
        types.Uuid,
        ForeignKey("media_item.guid", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )

    # Release information
    title: Mapped[str] = mapped_column(index=True, nullable=False)
    size: Mapped[int | None] = mapped_column(BigInteger)
    quality: Mapped[str | None] = mapped_column(index=True)

    # Structured release metadata (resolution, codec, source, languages, etc.)
    # Extracted from release title by library plugins
    # Use JSONB for PostgreSQL, JSON for other databases (like SQLite for testing)
    release_metadata: Mapped[dict | None] = mapped_column(
        types.JSON().with_variant(JSONB, "postgresql"), nullable=True
    )

    # Scoring for release selection
    score: Mapped[int] = mapped_column(default=0, index=True)

    # Blacklist reason — NULL means the release is usable,
    # any non-null value means it was blacklisted with that reason.
    blacklisted_reason: Mapped[str | None] = mapped_column(
        nullable=True, default=None, index=True
    )

    # Source information
    indexer_guid: Mapped[uuid.UUID | None] = mapped_column(
        types.Uuid,
        ForeignKey("indexer.guid", ondelete="SET NULL"),
        index=True,
    )

    # Download links
    links = relationship(
        "MediaReleaseLink", back_populates="release", cascade="all, delete-orphan"
    )

    # Timestamps
    created_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(UTC))
    publish_date: Mapped[datetime | None] = mapped_column()

    # Relationships
    media_item = relationship("MediaItem", back_populates="releases")
    indexer = relationship("Indexer", foreign_keys=[indexer_guid])


DOWNLOAD_LINK_TYPES = frozenset({"nzb", "magnet", "torrent", "youtube"})


def usable_release(link_types: frozenset[str] = DOWNLOAD_LINK_TYPES):
    """SQL predicate for a release with a nonempty, permitted transport."""
    return MediaRelease.blacklisted_reason.is_(None) & MediaRelease.links.any(
        MediaReleaseLink.link_type.in_(link_types)
        & MediaReleaseLink.blacklisted_reason.is_(None)
        & (func.trim(MediaReleaseLink.link) != "")
    )


def is_download_link(link) -> bool:
    """Legacy catalog URLs are metadata, not fetchable releases."""
    return getattr(link, "link_type", "nzb") in DOWNLOAD_LINK_TYPES


class MediaReleaseLink(Base):
    """
    Unified table for release download links.

    Replaces MovieReleaseLink, EpisodeReleaseLink, GameReleaseLink, AlbumReleaseLink.
    """

    __tablename__ = "media_release_link"

    guid: Mapped[uuid.UUID] = mapped_column(
        types.Uuid,
        primary_key=True,
        default=uuid.uuid4,
    )

    media_release_guid: Mapped[uuid.UUID] = mapped_column(
        types.Uuid,
        ForeignKey("media_release.guid", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )

    # Download link information
    link: Mapped[str] = mapped_column(nullable=False)
    link_type: Mapped[str] = mapped_column(
        index=True
    )  # "nzb", "torrent", "magnet", "youtube"

    created_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(UTC))
    blacklisted_reason: Mapped[str | None] = mapped_column(default=None)

    # Relationships
    release = relationship("MediaRelease", back_populates="links")
    downloads = relationship("Download", back_populates="media_release_link")
