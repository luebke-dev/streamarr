"""Shared download status normalization helpers."""

from __future__ import annotations

import asyncio
import logging

from streamarr.infrastructure.cache.redis_client import get_redis

logger = logging.getLogger(__name__)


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


# This short-lived hint only affects the loading indicator while a search runs.
# The task and then Download.priority carry the scheduling decision.
_PLAY_KEY = "download:play-now:"


async def note_playback_request(media_id) -> None:
    try:
        async with asyncio.timeout(0.3):
            redis = await get_redis()
            await redis.set(_PLAY_KEY + str(media_id), "1", ex=15 * 60)
    except Exception:
        logger.debug("Could not save playback state", exc_info=True)


async def playback_requested(media_id) -> bool:
    try:
        async with asyncio.timeout(0.3):
            redis = await get_redis()
            return await redis.get(_PLAY_KEY + str(media_id)) == "1"
    except Exception:
        logger.debug("Playback state unavailable", exc_info=True)
        return False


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
        elif status in ("completed", "failed", "cancelled", "imported", "seeding"):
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
