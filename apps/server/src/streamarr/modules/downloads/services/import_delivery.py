"""A job's durable completion receipt doubles as its import retry schedule."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.downloads.models.downloads import Download, DownloadStatus
from streamarr.modules.downloads.queries import SUPPORTED_DOWNLOAD

# A pending import may outlive the queue or worker. A running import holds
# the row lock, so recovery skips it even if the acknowledgement is late.
DELIVERY_TIMEOUT = timedelta(minutes=10)
MAX_DELIVERIES = 7


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def claim_import(job: Download, path: str, expected: list[str] | None = None) -> bool:
    """Claim the first verified completion under the caller's row lock."""
    if (
        job.status in DownloadStatus.TERMINAL
        or not path
        or isinstance(getattr(job, "import_receipt", None), dict)
    ):
        return False
    job.status = DownloadStatus.COMPLETED
    job.progress = 100.0
    job.speed_bps = 0
    job.import_receipt = {"path": path, "files": expected, "attempt": 1}
    job.import_due_at = _now() + DELIVERY_TIMEOUT
    job.error_reason = None
    return True


def clear_import(job: Download) -> None:
    job.import_due_at = None
    job.import_receipt = None


async def defer_import(
    db: AsyncSession, job: Download, path: str, expected: list[str] | None
) -> dict:
    """Preserve the exact file list across mount outages, without another grab."""
    claim_import(job, path, expected)
    receipt = job.import_receipt
    if not receipt or job.status != DownloadStatus.COMPLETED:
        raise ValueError("Only completed downloads with a receipt can be deferred")
    delay = min(30, 2 ** (receipt["attempt"] - 1))
    job.import_due_at = _now() + timedelta(minutes=delay)
    job.import_receipt = {**receipt, "waiting": True}
    job.error_reason = "Download storage unavailable. Retrying import."
    await db.commit()
    return {
        "success": False,
        "deferred": True,
        "blacklisted": False,
        "error": job.error_reason,
    }


async def resume_imports(db: AsyncSession, task) -> None:
    """Called from the existing per-minute refresh, including on worker restart."""
    now = _now()
    jobs = await db.scalars(
        select(Download)
        .where(
            SUPPORTED_DOWNLOAD,
            Download.status == DownloadStatus.COMPLETED,
            Download.import_due_at <= now,
        )
        .order_by(Download.import_due_at)
        .limit(50)
        .with_for_update(skip_locked=True)
        .execution_options(populate_existing=True)
    )
    deliveries = []
    for job in jobs:
        receipt = job.import_receipt
        if not receipt or receipt["attempt"] >= MAX_DELIVERIES:
            job.status = DownloadStatus.FAILED
            job.error_reason = (
                "Import retries exhausted. Check the download storage and worker."
            )
            clear_import(job)
            continue
        job.import_receipt = {
            **receipt,
            "attempt": receipt["attempt"] + 1,
            "waiting": False,
        }
        job.import_due_at = now + DELIVERY_TIMEOUT
        deliveries.append(
            (job.external_id, receipt["path"], receipt["files"], str(job.guid))
        )
    await db.commit()
    for payload in deliveries:
        await task.kiq(*payload)
