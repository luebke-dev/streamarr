"""Shared download status normalization helpers."""

from __future__ import annotations

import asyncio
import logging

from streamarr.infrastructure.cache.redis_client import get_redis
from streamarr.modules.downloads.clients.base import PLAY_NOW, PREFETCH

logger = logging.getLogger(__name__)

# Playback, release search and link retries can run in separate processes.
# Remember only the requested item, never the user or a source URL. Once a
# downloader has accepted it, its own queue persists the actual priority.
_PLAY_KEY = "download:play-now:"


async def note_playback_request(media_id, *, priority: int = PLAY_NOW) -> None:
    try:
        async with asyncio.timeout(0.3):
            redis = await get_redis()
            # A concurrent Play always wins, regardless of which worker writes first.
            await redis.set(
                _PLAY_KEY + str(media_id),
                str(priority),
                ex=15 * 60,
                nx=priority == PREFETCH,
            )
    except Exception:
        logger.debug("Could not save playback priority", exc_info=True)


async def requested_priority(media_id) -> int | None:
    try:
        async with asyncio.timeout(0.3):
            redis = await get_redis()
            value = await redis.get(_PLAY_KEY + str(media_id))
            if value == str(PREFETCH):
                return PREFETCH
            if value in ("1", str(PLAY_NOW)):
                return PLAY_NOW
    except Exception:
        logger.debug("Playback priority unavailable", exc_info=True)
    return None


async def playback_requested(media_id) -> bool:
    """Only explicit Play puts a client into the waiting-for-playback state."""
    return await requested_priority(media_id) == PLAY_NOW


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
    if normalized in {"pending", "queued", "preparing", "downloading", "searching"}:
        return normalized
    return normalized


def poll_snapshot(rows: list[dict]) -> dict[str, dict]:
    """History wins when the same job also appears in the queue."""
    items: dict[str, dict] = {}
    for item in rows:
        if not isinstance(item, dict):
            continue
        key, status = item.get("external_id"), item.get("status")
        if (
            not isinstance(key, str)
            or not key
            or not isinstance(status, str)
            or not status
        ):
            continue
        normalized = download_status_value(status)
        if normalized == "imported":
            # Only Streamarr's own import can set this state.
            continue
        if normalized in ("completed", "failed"):
            items[key] = {**item, "status": normalized.capitalize()}
        elif key not in items:
            items[key] = item
    return items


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
    try:
        async with asyncio.timeout(0.5):
            redis = await get_redis()
            actions = await redis.mget([_RETRY_KEY + r["guid"] for r in failed])
        for row, action in zip(failed, actions, strict=True):
            if action in ("alternative", "search"):
                row["retry_action"] = action
    except Exception:
        logger.debug("Retry receipts unavailable", exc_info=True)
