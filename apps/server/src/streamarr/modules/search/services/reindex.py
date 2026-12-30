"""Bounded, resumable catalog reads for API and worker indexing."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import nullcontext
from datetime import datetime
from time import monotonic
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import undefer

from streamarr.infrastructure.messaging.task_progress import checkpoint
from streamarr.infrastructure.search.catalog import (
    INDEX_BATCH_SIZE,
    INDEX_LOAD_OPTIONS,
    category_kinds,
)
from streamarr.infrastructure.search.elasticsearch import elasticsearch_service
from streamarr.modules.libraries.types.categories import category_for
from streamarr.modules.media.models.media import (
    INDEXED_MEDIA_TYPES,
    MediaItem,
    MediaType,
)
from streamarr.modules.search.schemas.search import SearchType

logger = logging.getLogger(__name__)


class ReindexStats(BaseModel):
    """Report document counts per library, including subtypes."""

    movies_indexed: int = 0
    movies_failed: int = 0
    shows_indexed: int = 0
    shows_failed: int = 0
    books_indexed: int = 0
    books_failed: int = 0
    music_indexed: int = 0
    music_failed: int = 0
    games_indexed: int = 0
    games_failed: int = 0
    total_time_seconds: float = 0

    def add(self, kind: MediaType, counts: dict[str, int]) -> None:
        category = (category_for(kind) or kind.value).lower()
        for key, suffix in (("success", "indexed"), ("failed", "failed")):
            field = f"{category}_{suffix}"
            setattr(self, field, getattr(self, field) + counts[key])


async def catalog_pages(
    db: AsyncSession,
    *,
    kinds: tuple[MediaType, ...] = INDEXED_MEDIA_TYPES,
    updated_since: datetime | None = None,
    guids: list[UUID] | None = None,
) -> AsyncIterator[list[MediaItem]]:
    """Page by stable ID and release our read transaction before each network call."""
    query = (
        select(MediaItem)
        .where(MediaItem.media_type.in_(kinds))
        .options(*INDEX_LOAD_OPTIONS)
        .order_by(MediaItem.guid)
        .limit(INDEX_BATCH_SIZE)
        .execution_options(populate_existing=True)
    )
    if MediaType.GAMES in kinds:
        # Only game batches need IGDB's alternate titles.
        query = query.options(undefer(MediaItem.extra_data))
    if updated_since is not None:
        query = query.where(MediaItem.updated_at >= updated_since)
    if guids is not None:
        query = query.where(MediaItem.guid.in_(guids))
    after = None
    while True:
        page = query if after is None else query.where(MediaItem.guid > after)
        async with nullcontext() if db.in_transaction() else db.begin():
            rows = list((await db.scalars(page)).all())
        if not rows:
            return
        after = rows[-1].guid
        yield rows
        if len(rows) < INDEX_BATCH_SIZE:
            return


async def reindex_catalog(
    db: AsyncSession, scope: SearchType = SearchType.ALL
) -> ReindexStats:
    started = monotonic()
    processed = 0
    totals = ReindexStats()
    if elasticsearch_service.client is None:
        await elasticsearch_service.initialize()
    if elasticsearch_service.client is None:
        raise RuntimeError("Elasticsearch service unavailable")
    for kind in category_kinds(scope):
        try:
            async for rows in catalog_pages(db, kinds=(kind,)):
                if await checkpoint(processed):
                    totals.total_time_seconds = monotonic() - started
                    return totals
                counts = await elasticsearch_service.bulk_index(rows)
                totals.add(kind, counts)
                processed += len(rows)
        except Exception as exc:
            logger.exception("Failed to reindex %s", kind.value)
            raise RuntimeError(f"Failed to reindex {kind.value}") from exc
    totals.total_time_seconds = monotonic() - started
    return totals
