"""Shared filters for live downloads. History keeps rows from retired clients."""

from collections.abc import Collection
from uuid import UUID

from sqlalchemy import func, select

from streamarr.modules.downloads.album_scope import covering_links
from streamarr.modules.downloads.models.downloader import Downloader
from streamarr.modules.downloads.models.downloads import Download, DownloadStatus
from streamarr.modules.downloads.schemas.downloader import (
    DOWNLOADER_TYPES,
    YTDLP_ENDPOINT,
)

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
