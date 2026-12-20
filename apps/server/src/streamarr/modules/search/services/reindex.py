"""Indexing jobs shared by the API and scheduled workers."""

import logging
from time import monotonic

from fastapi import HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.infrastructure.search.elasticsearch import elasticsearch_service
from streamarr.modules.media.models.media import MediaType
from streamarr.modules.media.services.media import MediaService

logger = logging.getLogger(__name__)


class ReindexStats(BaseModel):
    """Statistics for reindex operations."""

    movies_indexed: int
    shows_indexed: int
    movies_failed: int
    shows_failed: int
    books_indexed: int = 0
    books_failed: int = 0
    total_time_seconds: float


async def _reindex(db: AsyncSession, *kinds: MediaType) -> ReindexStats:
    """Index each collection in bounded pages and keep its failure count separate."""
    from streamarr.infrastructure.messaging.task_progress import checkpoint
    started = monotonic()
    processed = 0
    batch_size = 5000
    service = MediaService(db)
    totals = ReindexStats(
        movies_indexed=0, movies_failed=0, shows_indexed=0, shows_failed=0, total_time_seconds=0
    )
    indexers = {
        MediaType.MOVIES: elasticsearch_service.bulk_index_movies,
        MediaType.SHOWS: elasticsearch_service.bulk_index_shows,
        MediaType.BOOKS: elasticsearch_service.bulk_index_books,
    }
    for kind in kinds:
        index = indexers[kind]
        offset = 0
        try:
            while rows := await service.list_by_type(kind, limit=batch_size, offset=offset):
                if await checkpoint(processed):
                    totals.total_time_seconds = monotonic() - started
                    return totals
                result = await index(rows)
                processed += len(rows)
                if kind == MediaType.MOVIES:
                    totals.movies_indexed += result.get("success", 0)
                    totals.movies_failed += result.get("failed", 0)
                elif kind == MediaType.BOOKS:
                    totals.books_indexed += result.get("success", 0)
                    totals.books_failed += result.get("failed", 0)
                else:
                    totals.shows_indexed += result.get("success", 0)
                    totals.shows_failed += result.get("failed", 0)
                if len(rows) < batch_size:
                    break
                offset += batch_size
        except Exception as exc:
            logger.exception("Reindex failed for %s at offset %s", kind.value, offset)
            scope = "media" if len(kinds) > 1 else kind.value.lower()
            raise HTTPException(500, f"Failed to reindex {scope}") from exc
    totals.total_time_seconds = monotonic() - started
    return totals


async def reindex_movies_task(db: AsyncSession) -> ReindexStats:
    return await _reindex(db, MediaType.MOVIES)


async def reindex_shows_task(db: AsyncSession) -> ReindexStats:
    return await _reindex(db, MediaType.SHOWS)


async def reindex_all_task(db: AsyncSession) -> ReindexStats:
    return await _reindex(db, MediaType.MOVIES, MediaType.SHOWS, MediaType.BOOKS)
