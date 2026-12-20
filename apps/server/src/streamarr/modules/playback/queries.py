"""Read-only acquisition state shared by playback, availability and prefetch."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.downloads.models.downloads import Download, DownloadStatus
from streamarr.modules.media.models.media import MediaRelease, MediaReleaseLink


async def current_download(
    db: AsyncSession, item_id: UUID, *, include_importing: bool = True
) -> Download | None:
    # Completed downloads are awaiting import. Only the player displays that phase.
    excluded = (
        DownloadStatus.TERMINAL
        if include_importing
        else DownloadStatus.ACTIVE_EXCLUSIONS
    )
    result = await db.execute(
        select(Download)
        .join(
            MediaReleaseLink, Download.media_release_link_guid == MediaReleaseLink.guid
        )
        .join(MediaRelease, MediaReleaseLink.media_release_guid == MediaRelease.guid)
        .where(
            MediaRelease.media_item_guid == item_id, Download.status.notin_(excluded)
        )
        .order_by(Download.created_at.desc().nullslast(), Download.guid)
        .limit(1)
    )
    return result.scalars().first()


async def release_flags(db: AsyncSession, item_id: UUID) -> tuple[bool, bool]:
    """Check for releases and linked releases without materializing either collection."""
    releases = select(MediaRelease.guid).where(MediaRelease.media_item_guid == item_id)
    linked = releases.join(
        MediaReleaseLink, MediaReleaseLink.media_release_guid == MediaRelease.guid
    )
    result = await db.execute(select(releases.exists(), linked.exists()))
    has_releases, has_links = result.one()
    return has_releases, has_links


async def song_sources_failed(db: AsyncSession, item_id: UUID) -> bool:
    """A rejected song link is not a pending download. Leave alternatives usable."""
    sources = select(MediaReleaseLink.guid).join(
        MediaRelease, MediaReleaseLink.media_release_guid == MediaRelease.guid
    ).where(MediaRelease.media_item_guid == item_id)
    usable = sources.where(
        MediaRelease.blacklisted_reason.is_(None),
        MediaReleaseLink.blacklisted_reason.is_(None),
    )
    found, active = (await db.execute(select(sources.exists(), usable.exists()))).one()
    return bool(found and not active)
