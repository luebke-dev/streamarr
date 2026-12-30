"""Incremental + delta Elasticsearch sync.

Keeps the search index aligned with Postgres without a manual full reindex:

* ``reindex_media_item`` — re-index one item or a batch from a scan. Enqueued
  best-effort from ``MediaService`` so a missing broker never fails a DB write.
* ``remove_media_item_from_index`` — drop one item from the index after a
  delete (the media type is carried along because the row is already gone).
* ``reindex_recent_media`` — a periodic safety net that re-indexes everything
  touched in the last window, catching any enqueue that was lost.

Impl functions are kept separate from the ``@broker.task`` wrappers so the
test suite can drive them without booting the broker layer.
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime, timedelta

from streamarr.core.database import sessionmanager
from streamarr.infrastructure.messaging.broker import broker
from streamarr.infrastructure.search.elasticsearch import elasticsearch_service
from streamarr.modules.search.services.reindex import catalog_pages

logger = logging.getLogger(__name__)

# Overlap window for the delta safety net. A little larger than the schedule
# interval so nothing slips through between runs.
_DELTA_WINDOW_MINUTES = 20


async def _ensure_client() -> bool:
    """Return True when an ES client is available, initialising it lazily."""
    if elasticsearch_service.client is None:
        try:
            await elasticsearch_service.initialize()
        except Exception as exc:  # pragma: no cover - defensive
            logger.debug("Elasticsearch init failed during sync: %s", exc)
    return elasticsearch_service.client is not None


async def reindex_media_item_impl(media_item_guid: str | list[str]) -> None:
    if not await _ensure_client():
        return
    ids = [media_item_guid] if isinstance(media_item_guid, str) else media_item_guid
    async with sessionmanager.session() as db:
        async for rows in catalog_pages(db, guids=[uuid.UUID(value) for value in ids]):
            if len(rows) == 1:
                await elasticsearch_service.index_media_item(rows[0])
            else:
                await elasticsearch_service.bulk_index(rows)


async def remove_media_item_from_index_impl(
    media_item_guid: str, media_type: str
) -> None:
    """Remove a single media item from the index after a delete."""
    if not await _ensure_client():
        return
    await elasticsearch_service.delete_media_item(
        uuid.UUID(media_item_guid), media_type
    )


async def reindex_recent_media_impl(
    window_minutes: int = _DELTA_WINDOW_MINUTES,
) -> dict:
    """Reindex recently changed documents, including children, in bounded batches."""
    if not await _ensure_client():
        return {"skipped": "es_unavailable"}
    cutoff = datetime.now(UTC) - timedelta(minutes=window_minutes)
    reindexed = 0
    failed = 0
    async with sessionmanager.session() as db:
        async for rows in catalog_pages(db, updated_since=cutoff):
            counts = await elasticsearch_service.bulk_index(rows)
            reindexed += counts["success"]
            failed += counts["failed"]
    if reindexed or failed:
        logger.info("Delta reindex: %d indexed, %d failed", reindexed, failed)
    return {"reindexed": reindexed, "failed": failed}


@broker.task(task_name="streamarr.workers.search_index_worker:reindex_media_item")
async def reindex_media_item(media_item_guid: str | list[str]) -> None:
    """Re-index one changed item or a batch of scan results."""
    await reindex_media_item_impl(media_item_guid)


@broker.task(task_name="streamarr.workers.search_index_worker:remove_media_item_from_index")
async def remove_media_item_from_index(
    media_item_guid: str, media_type: str
) -> None:
    """Remove one media item from the index (enqueued after a delete)."""
    await remove_media_item_from_index_impl(media_item_guid, media_type)


@broker.task(task_name="streamarr.workers.search_index_worker:reindex_recent_media", schedule=[{"cron": "*/15 * * * *"}])  # Every 15 minutes
async def reindex_recent_media() -> dict:
    """Delta safety net: re-index recently changed items."""
    return await reindex_recent_media_impl()
