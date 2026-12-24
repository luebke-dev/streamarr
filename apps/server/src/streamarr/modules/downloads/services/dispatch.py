"""Serialize manual, automatic and retry grabs before contacting a client."""

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.downloads.models.downloader import Downloader
from streamarr.modules.downloads.models.downloads import Download, DownloadStatus
from streamarr.modules.downloads.queries import SUPPORTED_DOWNLOAD
from streamarr.modules.downloads.services.downloader import WEBHOOK_DOWNLOADERS
from streamarr.modules.media.models.media import MediaReleaseLink


async def reserve_download(db: AsyncSession, candidate: Download) -> Download | None:
    """Return the single active row. The caller commits the claim before dispatch."""
    link_id = candidate.media_release_link_guid
    await db.execute(
        select(MediaReleaseLink.guid)
        .where(MediaReleaseLink.guid == link_id)
        .with_for_update()
    )
    result = await db.execute(
        select(Download, SUPPORTED_DOWNLOAD)
        .where(
            Download.media_release_link_guid == link_id,
            Download.status.not_in(DownloadStatus.TERMINAL),
        )
        .order_by(
            Download.status == DownloadStatus.COMPLETED, Download.created_at.desc()
        )
        .limit(1)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    row = result.first()
    if row is not None:
        existing, supported = row
        # The unique release claim may still be held by a retired client.
        # Never move that job, acknowledge it as active or start a duplicate.
        return existing if supported else None
    db.add(candidate)
    return candidate


async def lock_submission(db: AsyncSession, job: Download, target: Downloader) -> bool:
    """Record the destination and stable job ID before the first request."""
    if target.type.lower() not in WEBHOOK_DOWNLOADERS.values():
        return False
    if job.dispatch_started_at is not None:
        # Only replay the same job on its original service.
        return job.downloader_id == target.guid and job.external_id == str(job.guid)
    job.dispatch_started_at = datetime.now(UTC).replace(tzinfo=None)
    job.downloader_id = target.guid
    job.external_id = str(job.guid)
    await db.commit()
    # A webhook or a second dispatch may have won the race after the commit.
    locked = await db.scalar(
        select(Download)
        .where(Download.guid == job.guid)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return (
        locked is not None
        and locked.status == DownloadStatus.PENDING
        and locked.downloader_id == target.guid
    )
