"""TrendingService – manages trending media import and list maintenance."""

import logging
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import selectinload

from streamarr.integrations.igdb.provider import IGDB
from streamarr.integrations.tmdb.provider import TMDB
from streamarr.modules.collections.models.list import (
    List,
    ListItem,
    ListItemType,
    ListType,
    ListVisibility,
)
from streamarr.modules.media.models.media import (
    MediaExternalId,
    MediaItem,
    MediaRelease,
    MediaType,
)
from streamarr.modules.settings.services.store import (
    get_igdb_credentials,
    get_tmdb_api_key,
)

logger = logging.getLogger(__name__)


class TrendingService:
    """Service for importing trending media from TMDB and maintaining trending lists."""

    def __init__(self, db) -> None:
        self.db = db
        self._tmdb: TMDB | None = None
        self._igdb: IGDB | None = None

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    async def _get_tmdb(self) -> TMDB:
        if self._tmdb is None:
            api_key = await get_tmdb_api_key(self.db)
            self._tmdb = TMDB(api_key=api_key)
        return self._tmdb

    async def _get_igdb(self) -> IGDB:
        if self._igdb is None:
            client_id, client_secret = await get_igdb_credentials(self.db)
            if not client_id or not client_secret:
                raise ValueError("IGDB credentials not configured")
            self._igdb = IGDB(client_id=client_id, client_secret=client_secret)
        return self._igdb

    async def _get_or_create_system_list(
        self,
        *,
        update_source: str,
        name: str,
        description: str,
    ) -> List:
        """Return the singleton SYSTEM list for ``update_source``, creating it race-safely.

        Backed by ``uq_list_global_update_source`` — the partial unique
        index for singleton (owner_guid NULL) system lists. Postgres only
        infers a partial unique index for ON CONFLICT when the statement
        repeats the predicate, so we mirror it in ``index_where=``.
        """
        stmt = (
            pg_insert(List)
            .values(
                name=name,
                description=description,
                list_type=ListType.SYSTEM,
                owner_guid=None,
                visibility=ListVisibility.PUBLIC,
                auto_update=True,
                update_source=update_source,
            )
            .on_conflict_do_nothing(
                index_elements=["update_source"],
                index_where=(
                    List.owner_guid.is_(None) & List.update_source.isnot(None)
                ),
            )
        )
        await self.db.execute(stmt)
        await self.db.commit()

        result = await self.db.execute(
            select(List).where(
                List.update_source == update_source,
                List.owner_guid.is_(None),
                List.list_type == ListType.SYSTEM,
            )
        )
        return result.scalar_one()

    # ------------------------------------------------------------------
    # Public API – discovery
    # ------------------------------------------------------------------

    async def _existing_external_id(
        self,
        provider: str,
        external_id: str,
        media_type: MediaType,
    ) -> bool:
        """Return True if a MediaItem already exists for (provider, external_id, type)."""
        result = await self.db.execute(
            select(MediaItem)
            .join(MediaExternalId)
            .where(MediaExternalId.external_id == external_id)
            .where(MediaExternalId.provider == provider)
            .where(MediaItem.media_type == media_type)
            .limit(1)
        )
        return result.scalar_one_or_none() is not None

    async def _missing_tmdb_ids(self, trending: dict, kind: MediaType) -> list[int]:
        ids = []
        for entry in trending.get("results", []):
            tmdb_id = entry.get("id")
            if tmdb_id is not None and not await self._existing_external_id("tmdb", str(tmdb_id), kind):
                ids.append(tmdb_id)
        return ids

    async def get_new_trending_movie_ids(self) -> list[int]:
        tmdb = await self._get_tmdb()
        return await self._missing_tmdb_ids(await tmdb.get_trending_movies(), MediaType.MOVIES)

    async def get_new_trending_show_ids(self) -> list[int]:
        tmdb = await self._get_tmdb()
        return await self._missing_tmdb_ids(await tmdb.get_trending_shows(), MediaType.SHOWS)

    # ------------------------------------------------------------------
    # Public API – list management
    # ------------------------------------------------------------------

    async def update_trending_movies_list(self) -> None:
        """Update (or create) the trending movies list using actual TMDB trending data."""
        try:
            trending_list = await self._get_or_create_system_list(
                update_source="trending_movies",
                name="Trending Movies",
                description="Currently trending movies from TMDB",
            )

            # Get actual trending movies from TMDB
            tmdb = await self._get_tmdb()
            trending = await tmdb.get_trending_movies()
            trending_tmdb_ids = [str(m["id"]) for m in trending.get("results", [])]

            # Find matching movies in DB by TMDB external ID, preserving trending order
            movies = []
            for tmdb_id in trending_tmdb_ids:
                result = await self.db.execute(
                    select(MediaItem)
                    .join(MediaExternalId)
                    .where(MediaExternalId.provider == "tmdb")
                    .where(MediaExternalId.external_id == tmdb_id)
                    .where(MediaItem.media_type == MediaType.MOVIES)
                    .limit(1)
                )
                movie = result.scalar_one_or_none()
                if movie:
                    movies.append(movie)

            # Search releases for movies that don't have any yet
            from streamarr.modules.acquisition.tasks import search_media_item_releases

            for movie in movies:
                # Eagerly load releases for this movie
                result = await self.db.execute(
                    select(MediaItem)
                    .where(MediaItem.guid == movie.guid)
                    .options(
                        selectinload(MediaItem.releases).selectinload(MediaRelease.links)
                    )
                )
                loaded = result.scalar_one_or_none()
                if loaded and not loaded.releases:
                    try:
                        await search_media_item_releases(str(movie.guid))
                    except Exception as e:
                        logger.warning("Failed to search releases for trending movie %s: %s", movie.guid, e)

            # Clear existing list items
            existing = await self.db.execute(
                select(ListItem).where(ListItem.list_guid == trending_list.guid)
            )
            for item in existing.scalars().all():
                await self.db.delete(item)

            # Add all trending movies that exist in DB (regardless of releases)
            for i, movie in enumerate(movies[:20]):
                self.db.add(
                    ListItem(
                        list_guid=trending_list.guid,
                        item_type=ListItemType.MOVIE,
                        item_guid=movie.guid,
                        order_index=i,
                    )
                )

            trending_list.item_count = len(movies[:20])
            trending_list.last_auto_update = datetime.now(UTC)
            await self.db.commit()
            logger.info(
                "Updated trending movies list: %s items (from %s TMDB trending)",
                len(movies[:20]), len(trending_tmdb_ids),
            )

        except Exception as e:
            logger.error("Failed to update trending movies list: %s", e)
            raise

    async def update_trending_shows_list(self) -> None:
        """Update (or create) the trending shows list using actual TMDB trending data."""
        try:
            trending_list = await self._get_or_create_system_list(
                update_source="trending_shows",
                name="Trending TV Shows",
                description="Currently trending TV shows from TMDB",
            )

            # Get actual trending shows from TMDB
            tmdb = await self._get_tmdb()
            trending = await tmdb.get_trending_shows()
            trending_tmdb_ids = [str(s["id"]) for s in trending.get("results", [])]

            # Find matching shows in DB by TMDB external ID
            shows = []
            for tmdb_id in trending_tmdb_ids:
                result = await self.db.execute(
                    select(MediaItem)
                    .join(MediaExternalId)
                    .where(MediaExternalId.provider == "tmdb")
                    .where(MediaExternalId.external_id == tmdb_id)
                    .where(MediaItem.media_type == MediaType.SHOWS)
                    .limit(1)
                )
                show = result.scalar_one_or_none()
                if show:
                    shows.append(show)

            # Clear existing list items
            existing = await self.db.execute(
                select(ListItem).where(ListItem.list_guid == trending_list.guid)
            )
            for item in existing.scalars().all():
                await self.db.delete(item)

            for i, show in enumerate(shows[:20]):
                self.db.add(
                    ListItem(
                        list_guid=trending_list.guid,
                        item_type=ListItemType.SHOW,
                        item_guid=show.guid,
                        order_index=i,
                    )
                )

            trending_list.item_count = len(shows[:20])
            trending_list.last_auto_update = datetime.now(UTC)
            await self.db.commit()
            logger.info(
                "Updated trending shows list: %s items (from %s TMDB trending)",
                len(shows[:20]), len(trending_tmdb_ids),
            )

        except Exception as e:
            logger.error("Failed to update trending shows list: %s", e)
            raise

    async def update_trending_games_list(self, provider: IGDB | None = None) -> dict:
        """Both scheduled and manual imports use a single ranked IGDB snapshot."""
        from streamarr.infrastructure.cache.control import clear_rendered_layout_cache
        from streamarr.modules.collections.services.list import ListService
        from streamarr.modules.metadata.services.metadata_refresh import MetadataService

        igdb = provider or await self._get_igdb()
        try:
            ranked = await igdb.get_trending_games()
        finally:
            if provider is None:
                await igdb.close()
                self._igdb = None

        trending = await self._get_or_create_system_list(
            update_source="trending_games",
            name="Trending Games",
            description="Currently trending games from IGDB",
        )
        # An empty/error response must never wipe the last successful chart.
        if not ranked:
            return {"status": "success", "message": "No trending items found", "imported_count": 0}

        metadata = MetadataService(self.db)
        existing = dict((await self.db.execute(
            select(MediaExternalId.external_id, MediaItem)
            .join(MediaItem, MediaExternalId.media_item_guid == MediaItem.guid)
            .where(
                MediaExternalId.provider == "igdb",
                MediaItem.media_type == MediaType.GAMES,
                MediaExternalId.external_id.in_([str(r["id"]) for r in ranked]),
            )
        )).tuples().all())
        items: list[tuple[UUID, str, int]] = []
        created = 0
        missing = []
        for game in ranked:
            external_id = str(game["id"])
            details = IGDB.normalize_game(game)
            item = existing.get(external_id)
            if item is None:
                result = await metadata.import_media(
                    igdb, external_id, "igdb", MediaType.GAMES, prefetched=details,
                )
                if not result:
                    continue
                item = result.item
                created += int(result.created)
            elif not item.backdrop_path or not item.poster_path or not item.description:
                missing.append((item, details))
            items.append((item.guid, ListItemType.GAME.value, len(items)))
        if missing:
            await metadata.fill_game_metadata(missing)
        if not items:
            return {"status": "success", "message": "No trending items found", "imported_count": 0}

        # Serialize just the list replacement, not the external API calls.
        await self.db.scalar(select(List.guid).where(List.guid == trending.guid).with_for_update())
        old = set(await self.db.scalars(select(ListItem.item_guid).where(ListItem.list_guid == trending.guid)))
        current = {row[0] for row in items}
        await ListService(self.db).replace_items(trending.guid, items)
        await clear_rendered_layout_cache("trending_games")
        return {
            "status": "success",
            "message": f"Successfully imported {created} trending items",
            "imported_count": created,
            "total_found": len(items),
            "list_guid": str(trending.guid),
            "items_added": len(current - old),
            "items_removed": len(old - current),
        }

    async def get_or_create_trending_movies_list(self) -> List:
        """Get or create the SYSTEM trending movies list (used by list-based APIs)."""
        return await self._get_or_create_system_list(
            update_source="trending_movies",
            name="Trending Movies",
            description="Daily trending movies from TMDB, updated hourly",
        )

    async def get_or_create_trending_shows_list(self) -> List:
        """Get or create the SYSTEM trending shows list (used by list-based APIs)."""
        return await self._get_or_create_system_list(
            update_source="trending_shows",
            name="Trending TV Shows",
            description="Daily trending TV shows from TMDB, updated hourly",
        )
