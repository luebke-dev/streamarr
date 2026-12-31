"""Serialize manual, automatic and retry grabs before contacting a client."""

import asyncio
import logging
import uuid
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from streamarr.infrastructure.messaging.broker import worker_task
from streamarr.infrastructure.storage import capacity
from streamarr.modules.downloads.album_scope import album_links, lock_album
from streamarr.modules.downloads.clients.base import PLAY_NOW, PREFETCH
from streamarr.modules.downloads.models.downloader import Downloader
from streamarr.modules.downloads.models.downloads import Download, DownloadStatus
from streamarr.modules.downloads.queries import (
    SUPPORTED_DOWNLOAD,
    source_claims,
    unblocked_source,
)
from streamarr.modules.downloads.services.download_status import ACCESS_DENIED
from streamarr.modules.downloads.services.downloader import (
    WEBHOOK_DOWNLOADERS,
    DownloaderClient,
    DownloaderService,
)
from streamarr.modules.media.models.media import MediaReleaseLink, MediaType
from streamarr.modules.media.services.media_hierarchy import is_show_tree

# Only these locally defined labels may leave the service boundary. Indexer
# URLs, response text and even exception strings can contain credentials.
_DESCRIPTOR_FAILURES = {
    "vpn_offline": "VPN offline",
    "timeout": "Indexer timeout",
    "connection": "Indexer connection failed",
    "read": "Indexer response incomplete",
    "invalid_url": "Download URL rejected",
    "too_large": "Download descriptor too large",
}
_SLOW_RETRY = (
    *ACCESS_DENIED,
    "Indexer HTTP 429",
    "Downloader HTTP 429",
)


def submission_error(exc: Exception) -> str:
    if not isinstance(exc, httpx.HTTPStatusError):
        return type(exc).__name__
    response = exc.response
    fallback = f"Downloader HTTP {response.status_code}"
    try:
        body = response.json()
    except (ValueError, RecursionError):
        return fallback
    if not isinstance(body, dict):
        return fallback
    code = body.get("descriptor_error")
    if not isinstance(code, str):
        return fallback
    if code == "upstream":
        status = body.get("source_status")
        if type(status) is int and 300 <= status <= 599:
            return f"Indexer HTTP {status}"
    return _DESCRIPTOR_FAILURES.get(code, fallback)


async def dispatch_download(
    media_type: str,
    link_guid: uuid.UUID,
    user_guid: str | None,
    *,
    reservation: uuid.UUID | None = None,
) -> None:
    """Route manual, automatic and retried grabs, including legacy MUSIC and SHOWS rows."""
    kind = media_type.upper()
    if kind in (MediaType.SONGS, MediaType.ALBUMS, "MUSIC"):
        task = worker_task("add_music_download")
    elif is_show_tree(kind):
        task = worker_task("add_show_download")
    else:
        task = worker_task("add_download")
    await task.kiq(str(link_guid), user_guid, str(reservation) if reservation else None)


async def promote_existing(
    client: DownloaderClient, job_id: str, priority: int
) -> None:
    """The live poll will reconcile a missed promotion with the durable request."""
    try:
        async with asyncio.timeout(1):
            await client.promote_job(job_id, priority=priority)
    except Exception:
        logging.getLogger(__name__).debug("Downloader promotion deferred")


async def _claim_scope(db: AsyncSession, candidate: Download):
    """Lock aliases of this source. A complete album may also cover sibling tracks."""
    link_id = candidate.media_release_link_guid
    if not link_id:
        return None
    claims = (await db.execute(source_claims(link_id))).all()
    if not claims or any(blocked for _, blocked in claims):
        return None
    scope = Download.media_release_link_guid.in_([guid for guid, _ in claims])
    if candidate.type in (MediaType.SONGS, MediaType.ALBUMS):
        album = await lock_album(db, link_id)
        if album is not None:
            candidate.type = MediaType.ALBUMS.value
            candidate.title = album.title
            scope = Download.media_release_link_guid.in_(album_links([album.guid]))
    return scope


async def reserve_download(
    db: AsyncSession, candidate: Download, *, reservation: uuid.UUID | None = None
) -> Download | None:
    """Return the single active row. The caller commits the claim before dispatch."""
    scope = await _claim_scope(db, candidate)
    if scope is None:
        return None
    link_id = candidate.media_release_link_guid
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
    if row is None:
        if reservation is not None:
            # Late broker deliveries must never recreate a finished job.
            return None
        db.add(candidate)
        return candidate

    existing, supported = row
    # A retired client may still hold the unique release claim.
    if not supported:
        return None
    if reservation is not None:
        # Only the original job may submit. Never promote a successor.
        if (
            existing.guid != reservation
            or existing.media_release_link_guid != link_id
            or existing.status != DownloadStatus.PENDING
        ):
            return None
    elif existing.status.lower() in DownloadStatus.PROMOTABLE:
        existing.priority = max(existing.priority, candidate.priority)
    return existing


def pending_submissions():
    """Keep the original row locked until dispatch commits or the check ends."""
    return (
        select(Download)
        .where(
            SUPPORTED_DOWNLOAD,
            Download.status == DownloadStatus.PENDING,
            Download.media_release_link_guid.is_not(None),
            Download.dispatch_started_at.is_not(None),
            Download.external_id.is_not(None),
        )
        .options(
            selectinload(Download.media_release_link).selectinload(
                MediaReleaseLink.release
            )
        )
        .with_for_update(skip_locked=True)
        .execution_options(populate_existing=True)
    )


async def missing_playback_job(
    db: AsyncSession, target: Downloader, client: DownloaderClient
) -> Download | None:
    """Retry a lost Play or prefetch submission only after a confirmed 404.

    Keep the row lock until _dispatch_pending commits. Live progress, paused
    jobs and terminal webhook processing all take precedence over a retry.
    """
    now = datetime.now(UTC).replace(tzinfo=None)
    job = await db.scalar(
        pending_submissions()
        .where(
            Download.downloader_id == target.guid,
            or_(
                and_(
                    Download.priority == PLAY_NOW,
                    Download.updated_at < now - timedelta(seconds=20),
                ),
                and_(
                    Download.priority == PREFETCH,
                    Download.updated_at < now - timedelta(minutes=1),
                ),
            ),
            or_(
                Download.error_reason.is_(None),
                Download.error_reason.not_in(_SLOW_RETRY),
            ),
            Download.created_at > now - timedelta(minutes=10),
        )
        .order_by(Download.priority.desc(), Download.updated_at, Download.guid)
        .limit(1)
    )
    if job is not None and await confirmed_missing(db, job, target, client):
        # A repeated ReadTimeout may leave error_reason unchanged.
        job.updated_at = now
        return job
    return None


async def confirmed_missing(
    db: AsyncSession, job: Download, target: Downloader, client: DownloaderClient
) -> bool:
    """An unavailable queue or unknown response is not proof of a missing job."""
    link = job.media_release_link
    if (
        job.external_id != str(job.guid)
        or job.downloader_id != target.guid
        or not link
        or not DownloaderService.compatible_clients([target], link.link_type)
        or not await db.scalar(
            select(MediaReleaseLink.guid).where(
                MediaReleaseLink.guid == link.guid,
                unblocked_source(link.release.media_item_guid),
            )
        )
    ):
        return False
    async with asyncio.timeout(3):
        if (
            await capacity.download_blockers()
            or (await client.get_control()).get("paused") is not False
        ):
            return False
        try:
            await client.get_job(job.external_id)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404:
                return True
            raise
    return False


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
        and locked.error_reason not in ACCESS_DENIED
        and locked.downloader_id == target.guid
    )
