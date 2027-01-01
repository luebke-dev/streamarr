"""Shared download status normalization helpers."""

from __future__ import annotations

import asyncio
import logging

from streamarr.infrastructure.cache.redis_client import get_redis

logger = logging.getLogger(__name__)


# Errors caused by our infrastructure (full disk, dead network, NNTP timeouts,
# downloader container down, etc.) say nothing about whether the release itself
# is good. Blacklisting on these cripples future auto-download attempts —
# the release stays excluded long after the underlying problem is fixed.
# Match conservatively: substring search on the lowercased reason. Anything
# matched here marks the *link* attempt as failed but lets the release stay
# selectable; everything else gets the legacy "release is bad" treatment.
_TRANSIENT_ERROR_FRAGMENTS: tuple[str, ...] = (
    "no space left on device",
    "disk full",
    "enospc",
    # Local filesystem / mount failures. A remote-backed download dir (e.g. an
    # rclone/FUSE mount) surfaces a FULL disk as a generic EIO ("I/O error
    # (os error 5)") rather than ENOSPC, so ENOSPC alone missed it and every
    # grab blacklisted its release. These are infra faults, never a bad release.
    "i/o error",
    "input/output error",
    "os error 5",
    "stale file handle",
    "transport endpoint is not connected",
    "no such file or directory",
    "cannot create dest dir",
    "cannot create temp dir",
    "write error",
    "read-only file system",
    "os error 28",  # ENOSPC surfaced as a raw errno by some backends
    "coordinator inspection unavailable",
    "connection refused",
    "connection reset",
    "connection timed out",
    "network is unreachable",
    "temporary failure in name resolution",
    "broken pipe",
    "read timeout",
    "operation timed out",
    "503 service unavailable",
    "502 bad gateway",
    "504 gateway timeout",
)


def is_transient_error(reason: str | None) -> bool:
    """Return True when *reason* indicates an infra problem, not a bad release."""
    if not reason:
        return False
    lowered = reason.lower()
    return any(fragment in lowered for fragment in _TRANSIENT_ERROR_FRAGMENTS)


# Authorization failures require a confirmed recovery. Never retry them on a timer.
ACCESS_DENIED = ("Indexer HTTP 401", "Indexer HTTP 403")


def can_retry_submission(job) -> bool:
    """Only these refused submissions have a stable ID on a known destination."""
    return (
        job.status == "pending"
        and job.error_reason in ACCESS_DENIED
        and job.dispatch_started_at is not None
        and job.external_id == str(job.guid)
        and job.media_release_link_guid is not None
    )


def download_status_value(status: object | None) -> str | None:
    """Return a lower-case string value for raw strings or enum-like statuses."""
    if status is None:
        return None
    value = getattr(status, "value", status)
    normalized = str(value).strip().lower().replace(" ", "_")
    return normalized or None


def download_phase(status: object | None) -> str | None:
    """Map low-level downloader statuses to user-facing progress phases."""
    normalized = download_status_value(status)
    if normalized in {"failed", "retrying", "retrying_release"}:
        return "retrying_release"
    if normalized in {"completed", "importing", "imported"}:
        return "importing"
    return normalized


# No late live command or poll may reopen these transfers. A completed
# download is still eligible for import, even though its transfer has ended.
FINISHED_TRANSFERS = ("completed", "failed", "cancelled", "imported", "seeding")


def poll_snapshot(rows: list[dict]) -> dict[str, dict]:
    """Accept only live states. A terminal row suppresses any stale duplicate."""
    items: dict[str, dict] = {}
    finished: set[str] = set()
    for item in rows:
        if not isinstance(item, dict):
            continue
        key = item.get("external_id")
        if not isinstance(key, str) or not key or key in finished:
            continue
        status = download_status_value(item.get("status"))
        if status in ("queued", "downloading", "paused"):
            items[key] = {**item, "status": status.capitalize()}
        elif status in FINISHED_TRANSFERS:
            finished.add(key)
            items.pop(key, None)
    return items


AUDIO_MATCH_REVIEW = "No unambiguous audio match for the requested title"


# Keep the acknowledgement of an actual enqueue separate from the failure.
# A failed job alone is not evidence that the worker retried it.
_RETRY_KEY = "admin:download:retry:"


async def note_retry(guid, action: str) -> None:
    if not guid:
        return
    try:
        async with asyncio.timeout(0.3):
            redis = await get_redis()
            await redis.set(_RETRY_KEY + str(guid), action, ex=7 * 86400)
    except Exception:
        logger.debug("Retry receipt unavailable", exc_info=True)


async def retry_receipts(rows: list[dict]) -> None:
    failed = [r for r in rows if download_status_value(r.get("status")) == "failed"]
    if not failed:
        return
    for row in failed:
        if row.get("error_reason") == AUDIO_MATCH_REVIEW:
            row["retry_action"] = "audio_review"
    try:
        async with asyncio.timeout(0.5):
            redis = await get_redis()
            actions = await redis.mget([_RETRY_KEY + r["guid"] for r in failed])
        for row, action in zip(failed, actions, strict=True):
            if action in ("alternative", "search"):
                row["retry_action"] = action
    except Exception:
        logger.debug("Retry receipts unavailable", exc_info=True)
