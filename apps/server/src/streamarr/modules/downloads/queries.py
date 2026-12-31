"""Shared filters for live downloads. History keeps rows from retired clients."""

from collections.abc import Collection
from uuid import UUID

from sqlalchemy import func, select, tuple_

from streamarr.modules.downloads.album_scope import covering_links
from streamarr.modules.downloads.models.downloader import Downloader
from streamarr.modules.downloads.models.downloads import Download, DownloadStatus
from streamarr.modules.downloads.schemas.downloader import (
    DOWNLOADER_TYPES,
    YTDLP_ENDPOINT,
)
from streamarr.modules.media.models.media import MediaRelease, MediaReleaseLink

SUPPORTED_DOWNLOADER = func.lower(Downloader.type).in_(DOWNLOADER_TYPES)
SUPPORTED_DOWNLOAD = Download.downloader_id.in_(
    select(Downloader.guid).where(SUPPORTED_DOWNLOADER).correlate(None)
)
ACTIVE_DOWNLOAD = SUPPORTED_DOWNLOAD & Download.status.not_in(
    DownloadStatus.ACTIVE_EXCLUSIONS
)


def youtube_service():
    return select(Downloader).where(
        Downloader.type == "ytdlp_downloader",
        Downloader.host == YTDLP_ENDPOINT,
        Downloader.ssl.is_(False),
        Downloader.verify_ssl.is_(True),
    )


async def youtube_unsearched(db, item_id) -> bool:
    """A search before this downloader was added cannot cover both sources."""
    from streamarr.modules.media.models.media import MediaItem

    newer = (
        youtube_service()
        .where(
            MediaItem.last_searched_at.is_(None)
            | (Downloader.created_at > MediaItem.last_searched_at)
        )
        .correlate(MediaItem)
    )
    query = select(MediaItem.guid).where(MediaItem.guid == item_id, newer.exists())
    return await db.scalar(query) is not None


def active_downloads(item_ids: Collection[UUID], *, include_importing: bool = False):
    """Include pack downloads that cover a track, even on a different mirror."""
    active = ACTIVE_DOWNLOAD
    if include_importing:
        active = SUPPORTED_DOWNLOAD & Download.status.not_in(DownloadStatus.TERMINAL)
    return select(Download).where(
        Download.media_release_link_guid.in_(covering_links(item_ids)), active
    )


async def has_active_download(
    db, media_item_guid: UUID, *, include_importing: bool = False
) -> bool:
    """Check all transports for this item before claiming another release."""
    jobs = active_downloads([media_item_guid], include_importing=include_importing)
    return bool(await db.scalar(select(jobs.exists())))


# Descriptor URLs are opaque. Keep the complete query string inside SQL
# and always scope comparisons to the media item that owns the release.
_SOURCE = (MediaReleaseLink.link_type, func.trim(MediaReleaseLink.link))
_BLOCKED = MediaReleaseLink.blacklisted_reason.is_not(
    None
) | MediaRelease.blacklisted_reason.is_not(None)


def source_claims(link_id: UUID):
    """Lock identical offers in the same order, even when their row IDs differ."""
    identity = (MediaRelease.media_item_guid, *_SOURCE)
    requested = (
        select(*identity)
        .join(MediaRelease.links)
        .where(MediaReleaseLink.guid == link_id)
        .correlate(None)
    )
    return (
        select(MediaReleaseLink.guid, _BLOCKED)
        .join(MediaReleaseLink.release)
        .where(tuple_(*identity).in_(requested))
        .order_by(MediaReleaseLink.guid)
        .with_for_update(of=MediaReleaseLink, key_share=True)
    )


def unblocked_source(item_id: UUID, *, exclude: UUID | None = None):
    """Exclude failed copies of a URL and, for a mirror, the original URL itself."""
    blocked = (
        _BLOCKED if exclude is None else _BLOCKED | (MediaReleaseLink.guid == exclude)
    )
    failed = (
        select(*_SOURCE)
        .join(MediaRelease.links)
        .where(MediaRelease.media_item_guid == item_id, blocked)
        .correlate(None)
    )
    return tuple_(*_SOURCE).not_in(failed)
