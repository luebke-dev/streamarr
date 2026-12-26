"""Shared background import locks and dispatch for search results."""

import logging
from typing import TypedDict

from redis.asyncio import Redis

from streamarr.infrastructure.cache.redis_client import get_redis
from streamarr.modules.search.schemas.search import SearchType

logger = logging.getLogger(__name__)

# Redis key prefix / TTL for import locks. Defined here (single source of
# truth) and re-exported by streamarr.modules.search.services.search for the public API.
IMPORT_LOCK_PREFIX = "streamarr:import_lock:"
IMPORT_LOCK_TTL_SECONDS = 300  # 5 minutes


class ImportedItem(TypedDict):
    guid: str
    library_guid: str | None


class SearchImportQueueMixin:
    """Import locking and queue dispatch for search results.

    Mixed into :class:`streamarr.modules.search.services.search.SearchService`.
    """

    # Tests may inject a dedicated client. The normal path borrows the shared pool.
    _redis: Redis | None = None

    async def _get_redis(self) -> Redis:
        return self._redis if self._redis is not None else await get_redis()

    # ── Redis import locks ───────────────────────────────────────────────

    async def _acquire_import_lock(self, media_type: str, external_id: int | str) -> bool:
        """
        Try to acquire a lock for importing a media item.

        Returns True if lock was acquired (item should be queued for import).
        Returns False if lock already exists (item is already being imported).
        """
        redis = await self._get_redis()
        lock_key = f"{IMPORT_LOCK_PREFIX}{media_type}:{external_id}"

        # SET with NX (only set if not exists) and EX (expiry in seconds)
        result = await redis.set(lock_key, "1", nx=True, ex=IMPORT_LOCK_TTL_SECONDS)

        if result:
            logger.debug("Acquired import lock for %s %s", media_type, external_id)
            return True
        else:
            logger.debug("Import lock already exists for %s %s", media_type, external_id)
            return False

    async def _release_import_lock(self, media_type: str, external_id: int | str) -> None:
        """Release a previously acquired import lock."""
        redis = await self._get_redis()
        await redis.delete(f"{IMPORT_LOCK_PREFIX}{media_type}:{external_id}")

    # ── Background import queue ───────────────────────────────────────────

    @staticmethod
    async def _dispatch_import(hit_type: SearchType, external_id: int | str) -> None:
        """Send a single item to the appropriate import worker task."""
        from streamarr.modules.metadata.tasks import (
            import_book,
            import_game,
            import_movie,
            import_show,
        )

        if hit_type == SearchType.BOOKS:
            await import_book.kiq(str(external_id))
            logger.debug("Queued book import: OpenLibrary %s", external_id)
        elif hit_type == SearchType.MOVIES:
            await import_movie.kiq(int(external_id))
            logger.debug("Queued movie import: TMDB %s", external_id)
        elif hit_type == SearchType.SHOWS:
            await import_show.kiq(int(external_id))
            logger.debug("Queued show import: TMDB %s", external_id)
        elif hit_type == SearchType.GAMES:
            await import_game.kiq(int(external_id))
            logger.debug("Queued game import: IGDB %s", external_id)

    async def _dispatch_pending(self, pending: list[tuple[SearchType, int | str]]) -> None:
        for kind, external_id in pending:
            try:
                if await self._acquire_import_lock(kind.name, external_id):
                    await self._dispatch_import(kind, external_id)
            except Exception as exc:
                logger.warning("Failed to queue import for %s %s: %s", kind, external_id, exc)
