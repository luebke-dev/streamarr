"""Shared filters for live downloads. History keeps rows from retired clients."""

from sqlalchemy import func, select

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


async def has_active_download(
    db, media_item_guid, *, include_importing: bool = False
) -> bool:
    """Check all transports for this item before claiming another release."""
    from streamarr.modules.media.models.media import MediaRelease, MediaReleaseLink

    active = ACTIVE_DOWNLOAD
    if include_importing:
        active = SUPPORTED_DOWNLOAD & Download.status.not_in(DownloadStatus.TERMINAL)
    return (
        await db.scalar(
            select(Download.guid)
            .join(
                MediaReleaseLink,
                Download.media_release_link_guid == MediaReleaseLink.guid,
            )
            .join(
                MediaRelease, MediaReleaseLink.media_release_guid == MediaRelease.guid
            )
            .where(MediaRelease.media_item_guid == media_item_guid, active)
            .limit(1)
        )
        is not None
    )
