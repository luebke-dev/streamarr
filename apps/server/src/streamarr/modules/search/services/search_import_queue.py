"""Shared background import locks and dispatch for search results."""

import logging
from typing import Any, TypedDict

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
    """Import locking, queue dispatch and synchronous provider imports.

    Mixed into :class:`streamarr.modules.search.services.search.SearchService`.
    """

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
    async def _dispatch_import(hit_type, hit: dict, external_id) -> None:
        """Send a single item to the appropriate import worker task."""
        from streamarr.modules.metadata.tasks import (
            import_book,
            import_game,
            import_movie,
            import_show,
        )

        if hit_type == SearchType.BOOKS:
            await import_book.kiq(external_id)
            logger.debug("Queued book import: OpenLibrary %s", external_id)
        elif hit_type == SearchType.MOVIES:
            await import_movie.kiq(external_id)
            logger.debug("Queued movie import: TMDB %s", external_id)
        elif hit_type == SearchType.SHOWS:
            await import_show.kiq(external_id)
            logger.debug("Queued show import: TMDB %s", external_id)
        elif hit_type == SearchType.GAMES:
            await import_game.kiq(external_id)
            logger.debug("Queued game import: IGDB %s", external_id)

    async def _queue_imports(self, hits: list[dict], search_type: SearchType) -> None:
        """
        Queue search results for metadata import.

        Only queues items that:
        1. Have an active library for their type
        2. Don't already exist in the library
        3. Don't have an existing import lock (not already queued)
        """
        try:
            active_types = await self._get_active_library_types()

            for hit in hits:
                resolved = self._resolve_hit_provider(hit, fallback_type=search_type)
                if not resolved:
                    continue
                external_id, provider, type_str, media_type = resolved

                # Import only the music that the user explicitly opens.
                if type_str == "MUSIC":
                    continue
                if type_str not in active_types:
                    logger.info(
                        "Skipping import for %s %s - no active %s library (active: %s)",
                        provider, external_id, type_str, active_types,
                    )
                    continue

                try:
                    if await self._exists_in_library(provider, external_id, media_type):
                        logger.debug("Skipping import for %s %s - already in library", provider, external_id)
                        continue

                    if not await self._acquire_import_lock(type_str, external_id):
                        logger.info("Skipping import for %s %s - already queued (lock exists)", provider, external_id)
                        continue

                    hit_type = hit.get("type", search_type)
                    logger.info("Dispatching import: type=%s provider=%s id=%s", hit_type, provider, external_id)
                    await self._dispatch_import(hit_type, hit, external_id)

                except Exception as e:
                    logger.warning("Failed to queue import for %s %s: %s", provider, external_id, e)

        except ImportError as e:
            logger.warning("Could not import worker tasks for queuing: %s", e)
        except Exception as e:
            logger.error("Error queuing imports: %s", e)

    # ── Per-provider synchronous import helpers ───────────────────────────

    async def _import_igdb_game(self, external_id, media_service) -> Any:
        """Fetch and persist a game from IGDB. Returns the new MediaItem."""
        from datetime import UTC
        from datetime import datetime as dt

        from streamarr.modules.media.models.media import AvailabilityStatus, MediaType

        igdb = await self._get_igdb_client()
        if not igdb:
            logger.error("IGDB client not available for synchronous import")
            return None

        details = await igdb.get_game_details(int(external_id))
        if not details:
            logger.error("IGDB returned no details for game %s", external_id)
            return None

        release_date = None
        if details.get("first_release_date"):
            try:
                release_date = dt.fromtimestamp(details["first_release_date"], tz=UTC).date()
            except (OSError, ValueError):
                logger.debug("Invalid IGDB timestamp: %s", details["first_release_date"])

        media_item = await media_service.create_media_item(
            media_type=MediaType.GAMES,
            title=details.get("name", "Unknown"),
            description=details.get("summary"),
            release_date=release_date,
            poster_path=self._igdb_cover_url(details.get("cover")),
            availability_status=AvailabilityStatus.DOWNLOADABLE,
            commit=False,
        )

        await media_service.add_external_id(
            media_item_guid=media_item.guid,
            provider="igdb",
            external_id=str(external_id),
            commit=False,
        )

        genres = [g.get("name") for g in details.get("genres", []) if g.get("name")]
        if genres:
            await media_service.set_genres(media_item.guid, genres, commit=False)

        return media_item
