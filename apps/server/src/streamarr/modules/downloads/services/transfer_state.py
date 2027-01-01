"""Reconcile live downloader state without overwriting an import or a failure."""

import math

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.infrastructure.observability.metrics import record_download_transition
from streamarr.modules.downloads.clients.base import PLAY_NOW, PREFETCH, JobFinished
from streamarr.modules.downloads.models.downloader import Downloader
from streamarr.modules.downloads.models.downloads import Download, DownloadStatus
from streamarr.modules.downloads.services.dispatch import promote_existing
from streamarr.modules.downloads.services.download_status import (
    FINISHED_TRANSFERS,
    poll_snapshot,
)
from streamarr.modules.downloads.services.downloader import DownloaderClient


async def acknowledge_transfer(
    db: AsyncSession, download: Download, status: str
) -> Download | None:
    """Apply a pause/resume reply only to the transfer that received the command."""
    acknowledged = {
        "queued": DownloadStatus.QUEUED,
        "paused": DownloadStatus.PAUSED,
        "downloading": DownloadStatus.DOWNLOADING,
    }[status]
    # Do not lock the row across network I/O. A webhook, worker or another
    # command may have committed between reading the job and receiving its reply.
    key = download.guid
    identity = download.downloader_id, download.external_id
    changed = await db.scalar(
        update(Download)
        .where(
            Download.guid == key,
            Download.downloader_id == download.downloader_id,
            Download.external_id == download.external_id,
            Download.status == download.status,
        )
        .values(status=acknowledged, speed_bps=0)
        .returning(Download.guid)
        .execution_options(synchronize_session="fetch")
    )
    await db.commit()
    if changed is not None:
        return download
    current = await db.get(Download, key, populate_existing=True)
    if current is None:
        return None
    if current.status.lower() in FINISHED_TRANSFERS:
        raise JobFinished(current.status.lower())
    if (
        identity != (current.downloader_id, current.external_id)
        or current.status.lower() != status
    ):
        raise ValueError("Transfer changed while processing the command")
    return current


def _poll_number(value, fallback):
    try:
        number = float(value)
    except (ValueError, TypeError, OverflowError):
        return fallback
    return number if math.isfinite(number) and number >= 0 else fallback


def _apply_poll_item(download: Download, item: dict) -> bool:
    previous = download.status, download.progress, download.speed_bps
    status = item["status"]
    progress = _poll_number(item.get("progress"), download.progress)
    speed = _poll_number(item.get("speed_bps"), 0)
    if previous[0] == DownloadStatus.PENDING:
        # A live snapshot is also an acknowledgement after a lost response.
        download.error_reason = None
    download.status = status
    if progress is not None:
        download.progress = min(progress, 100.0)
    download.speed_bps = (
        min(int(speed), 2**63 - 1) if status == DownloadStatus.DOWNLOADING else 0
    )
    if previous[0] != status:
        record_download_transition(previous[0], status, "poll")
    return previous != (download.status, download.progress, download.speed_bps)


async def sync_live_transfers(
    db: AsyncSession, downloader: Downloader, client: DownloaderClient
) -> int:
    items = poll_snapshot(await client.get_downloads())
    if not items:
        return 0
    result = await db.execute(
        select(Download)
        .where(
            Download.downloader_id == downloader.guid,
            Download.external_id.in_(items),
            func.lower(Download.status).not_in(FINISHED_TRANSFERS),
        )
        .with_for_update(skip_locked=True)
        .execution_options(populate_existing=True)
    )
    updated = 0
    promotions: list[tuple[str, int]] = []
    for download in result.scalars().all():
        job_id = download.external_id
        if not job_id:
            continue
        item = items[job_id]
        actual = item.get("priority")
        if isinstance(actual, int) and 1 <= actual <= PLAY_NOW:
            if actual > download.priority:
                # Preserve a boost accepted before the server update.
                download.priority = actual
            elif (
                actual < download.priority
                and download.priority in (PREFETCH, PLAY_NOW)
                and item["status"] != DownloadStatus.PAUSED
            ):
                promotions.append((job_id, download.priority))
        if _apply_poll_item(download, item):
            updated += 1
    await db.commit()
    for job_id, priority in promotions:
        await promote_existing(client, job_id, priority)
    return updated
