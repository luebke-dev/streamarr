"""Read-only acquisition state shared by playback, availability and prefetch."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from streamarr.modules.downloads.models.downloads import Download, DownloadStatus
from streamarr.modules.downloads.queries import (
    SUPPORTED_DOWNLOAD,
    youtube_service,
    youtube_unsearched,
)
from streamarr.modules.media.models.media import (
    DOWNLOAD_LINK_TYPES,
    MediaRelease,
    MediaReleaseLink,
    usable_release,
)


async def current_download(db: AsyncSession, item_id: UUID) -> Download | None:
    """Include completed downloads while they are awaiting import."""
    result = await db.execute(
        select(Download)
        .options(joinedload(Download.downloader))
        .join(
            MediaReleaseLink, Download.media_release_link_guid == MediaReleaseLink.guid
        )
        .join(MediaRelease, MediaReleaseLink.media_release_guid == MediaRelease.guid)
        .where(
            MediaRelease.media_item_guid == item_id,
            SUPPORTED_DOWNLOAD,
            Download.status.notin_(DownloadStatus.TERMINAL),
            MediaReleaseLink.link_type.in_(DOWNLOAD_LINK_TYPES),
        )
        .order_by(Download.created_at.desc().nullslast(), Download.guid)
        .limit(1)
    )
    return result.scalars().first()


async def release_flags(db: AsyncSession, item_id: UUID) -> tuple[bool, bool]:
    """Check for releases and linked releases without materializing either collection."""
    releases = select(MediaRelease.guid).where(MediaRelease.media_item_guid == item_id)
    linked = releases.where(
        usable_release(DOWNLOAD_LINK_TYPES - {"youtube"})
        | (youtube_service().exists() & usable_release(frozenset({"youtube"})))
    )
    unlinked = releases.where(MediaRelease.blacklisted_reason.is_(None), ~MediaRelease.links.any())
    result = await db.execute(select(unlinked.exists(), linked.exists()))
    has_unlinked, has_links = result.one()
    return has_unlinked or has_links, has_links


async def song_sources_failed(db: AsyncSession, item_id: UUID) -> bool:
    """A rejected song link is not a pending download. Leave alternatives usable."""
    sources = (
        select(MediaReleaseLink.guid)
        .join(MediaRelease, MediaReleaseLink.media_release_guid == MediaRelease.guid)
        .where(
            MediaRelease.media_item_guid == item_id,
            MediaReleaseLink.link_type.in_(DOWNLOAD_LINK_TYPES),
            (MediaReleaseLink.link_type != "youtube") | youtube_service().exists(),
        )
    )
    usable = sources.where(
        MediaRelease.blacklisted_reason.is_(None),
        MediaReleaseLink.blacklisted_reason.is_(None),
    )
    found, active = (await db.execute(select(sources.exists(), usable.exists()))).one()
    return bool(found and not active and not await youtube_unsearched(db, item_id))
