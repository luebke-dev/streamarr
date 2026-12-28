"""Serialize manual, automatic and retry grabs before contacting a client."""

import asyncio
import logging
import uuid
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from streamarr.infrastructure.messaging.broker import worker_task
from streamarr.infrastructure.storage import capacity
from streamarr.modules.downloads.album_scope import album_links, lock_album
from streamarr.modules.downloads.clients.base import PLAY_NOW
from streamarr.modules.downloads.models.downloader import Downloader
from streamarr.modules.downloads.models.downloads import Download, DownloadStatus
from streamarr.modules.downloads.queries import SUPPORTED_DOWNLOAD
from streamarr.modules.downloads.services.downloader import (
    WEBHOOK_DOWNLOADERS,
    DownloaderClient,
    DownloaderService,
)
from streamarr.modules.media.models.media import MediaReleaseLink, MediaType
from streamarr.modules.media.services.media_hierarchy import is_show_tree


async def dispatch_download(
    media_type: str, link_guid: uuid.UUID, user_guid: str | None
) -> None:
    """Route manual, automatic and retried grabs, including legacy MUSIC and SHOWS rows."""
    kind = media_type.upper()
    if kind in (MediaType.SONGS, MediaType.ALBUMS, "MUSIC"):
        task = worker_task("add_music_download")
    elif is_show_tree(kind):
        task = worker_task("add_show_download")
    else:
        task = worker_task("add_download")
    await task.kiq(str(link_guid), user_guid)


async def promote_existing(
    client: DownloaderClient, job_id: str, priority: int
) -> None:
    """The live poll will reconcile a missed promotion with the durable request."""
    try:
        async with asyncio.timeout(1):
            await client.promote_job(job_id, priority=priority)
    except Exception:
        logging.getLogger(__name__).debug("Downloader promotion deferred")


async def reserve_download(db: AsyncSession, candidate: Download) -> Download | None:
    """Return the single active row. The caller commits the claim before dispatch."""
    link_id = candidate.media_release_link_guid
    await db.execute(
        select(MediaReleaseLink.guid)
        .where(MediaReleaseLink.guid == link_id)
        .with_for_update()
    )
    scope = Download.media_release_link_guid == link_id
    if link_id and candidate.type in (MediaType.SONGS, MediaType.ALBUMS):
        album = await lock_album(db, link_id)
        if album is not None:
            candidate.type = MediaType.ALBUMS.value
            candidate.title = album.title
            scope = Download.media_release_link_guid.in_(album_links([album.guid]))
    result = await db.execute(
        select(Download, SUPPORTED_DOWNLOAD)
        .where(
            scope,
            Download.status.not_in(DownloadStatus.TERMINAL),
        )
        .order_by(
            Download.media_release_link_guid != link_id,
            Download.status == DownloadStatus.COMPLETED,
            Download.created_at.desc(),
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
        if not supported:
            return None
        if existing.status.lower() in DownloadStatus.PROMOTABLE:
            existing.priority = max(existing.priority, candidate.priority)
        return existing
    db.add(candidate)
    return candidate


async def missing_playback_job(
    db: AsyncSession, target: Downloader, client: DownloaderClient
) -> Download | None:
    """Retry a lost Play submission only after the same client confirms a 404.

    Keep the row lock until _dispatch_pending commits. Live progress, paused
    jobs and terminal webhook processing all take precedence over a retry.
    """
    now = datetime.now(UTC).replace(tzinfo=None)
    job = await db.scalar(
        select(Download)
        .where(
            Download.downloader_id == target.guid,
            Download.status == DownloadStatus.PENDING,
            Download.priority == PLAY_NOW,
            Download.media_release_link_guid.is_not(None),
            Download.dispatch_started_at.is_not(None),
            Download.external_id.is_not(None),
            Download.updated_at < now - timedelta(seconds=20),
            Download.created_at > now - timedelta(minutes=10),
        )
        .order_by(Download.updated_at, Download.guid)
        .limit(1)
        .options(
            selectinload(Download.media_release_link).selectinload(
                MediaReleaseLink.release
            )
        )
        .with_for_update(skip_locked=True)
        .execution_options(populate_existing=True)
    )
    if (
        job is None
        or job.external_id != str(job.guid)
        or not job.media_release_link
        or not DownloaderService.compatible_clients(
            [target], job.media_release_link.link_type
        )
    ):
        return None
    async with asyncio.timeout(3):
        if (
            await capacity.download_blockers()
            or (await client.get_control()).get("paused") is not False
        ):
            return None
        try:
            await client.get_job(job.external_id)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404:
                # A repeated ReadTimeout may leave error_reason unchanged.
                job.updated_at = now
                return job
            raise
    return None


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
