"""TrendingService – manages trending media import and list maintenance."""

import logging
from uuid import UUID

from sqlalchemy import literal, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from streamarr.infrastructure.cache.control import clear_rendered_layout_cache
from streamarr.infrastructure.messaging.broker import worker_task
from streamarr.integrations.igdb.provider import IGDB
from streamarr.integrations.tmdb.provider import TMDB
from streamarr.modules.collections.models.list import (
    List,
    ListItem,
    ListItemType,
    ListType,
    ListVisibility,
)
from streamarr.modules.collections.services.list import ListService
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
    """Maintain ranked system lists across scheduled and manual imports."""

    _charts = {
        MediaType.MOVIES: ("trending_movies", "Trending Movies", ListItemType.MOVIE),
        MediaType.SHOWS: ("trending_shows", "Trending TV Shows", ListItemType.SHOW),
        MediaType.GAMES: ("trending_games", "Trending Games", ListItemType.GAME),
    }

    @classmethod
    def chart_sources(cls) -> dict[str, MediaType]:
        return {source: kind for kind, (source, _, _) in cls._charts.items()}

    def __init__(self, db) -> None:
        self.db = db
        self._igdb: IGDB | None = None

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    async def _get_tmdb(self) -> TMDB | None:
        api_key = await get_tmdb_api_key(self.db)
        return TMDB(api_key=api_key) if api_key else None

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

    async def fetch_tmdb_ids(self, kind: MediaType) -> list[int]:
        """One ranked snapshot for both discovery and list replacement."""
        tmdb = await self._get_tmdb()
        if tmdb is None:
            return []
        try:
            if kind == MediaType.MOVIES:
                response = await tmdb.get_trending_movies()
            elif kind == MediaType.SHOWS:
                response = await tmdb.get_trending_shows()
            else:
                raise ValueError(f"Unsupported TMDB chart: {kind}")
        finally:
            await tmdb.close()
        return list(
            dict.fromkeys(
                entry["id"]
                for entry in response.get("results", [])
                if entry.get("id") is not None
            )
        )

    @staticmethod
    def _tmdb_filter(kind: MediaType, ranked: list[int]):
        # Movies and shows may have the same external ID. The composite
        # foreign key enforces the type without loading the complete media item.
        return (
            MediaExternalId.provider == "tmdb",
            MediaExternalId.media_type == kind,
            MediaExternalId.external_id.in_([str(value) for value in ranked]),
        )

    async def missing_tmdb_ids(self, kind: MediaType, ranked: list[int]) -> list[int]:
        if not ranked:
            return []
        known = set(
            await self.db.scalars(
                select(MediaExternalId.external_id).where(
                    *self._tmdb_filter(kind, ranked)
                )
            )
        )
        return [value for value in ranked if str(value) not in known]

    async def update_tmdb_list(self, kind: MediaType, ranked: list[int]) -> None:
        # Only movies lacking releases need an indexer search. Load neither
        # the potentially large release lists nor the links themselves.
        has_release = (
            select(MediaRelease.guid)
            .where(MediaRelease.media_item_guid == MediaExternalId.media_item_guid)
            .exists()
            if kind == MediaType.MOVIES
            else literal(True)
        )
        rows = await self.db.execute(
            select(
                MediaExternalId.external_id,
                MediaExternalId.media_item_guid,
                has_release,
            ).where(*self._tmdb_filter(kind, ranked))
        )
        by_id = {external_id: (guid, found) for external_id, guid, found in rows}
        matched = [by_id[str(value)] for value in ranked if str(value) in by_id][:20]
        await self.save_ranking(kind, [guid for guid, _ in matched])
        for guid, found in matched:
            if not found:
                try:
                    await worker_task("search_media_item_releases").kiq(str(guid))
                except Exception:
                    logger.warning(
                        "Cannot enqueue release search for %s", guid, exc_info=True
                    )

    async def save_ranking(self, kind: MediaType, ordered: list[UUID]) -> dict:
        """Serialize just the replacement and preserve the last nonempty chart."""
        source, title, item_type = self._charts[kind]
        provider = "IGDB" if kind == MediaType.GAMES else "TMDB"
        chart = await self._get_or_create_system_list(
            update_source=source, name=title, description=f"{title} from {provider}"
        )
        guids = list(dict.fromkeys(ordered))
        if not guids:
            return {"list_guid": str(chart.guid), "items_added": 0, "items_removed": 0}
        await self.db.scalar(
            select(List.guid).where(List.guid == chart.guid).with_for_update()
        )
        old = set(
            await self.db.scalars(
                select(ListItem.item_guid).where(ListItem.list_guid == chart.guid)
            )
        )
        items = [(guid, item_type.value, pos) for pos, guid in enumerate(guids)]
        await ListService(self.db).replace_items(chart.guid, items)
        await clear_rendered_layout_cache(source)
        return {
            "list_guid": str(chart.guid),
            "items_added": len(set(guids) - old),
            "items_removed": len(old - set(guids)),
        }

    async def search_missing_games(self, ranked: list[UUID]) -> int:
        """Check the chart after import, never as a side effect of viewing a page."""
        from streamarr.modules.acquisition.services import search_dispatch
        from streamarr.modules.indexers.services.indexer import IndexerService
        from streamarr.modules.libraries.services.catalog_availability import (
            browse_sources,
            download_sources,
        )
        from streamarr.modules.libraries.services.library import LibraryService

        if (
            not ranked
            or "GAMES" in await LibraryService(self.db).get_disabled_media_types()
        ):
            return 0
        downloads = await download_sources(self.db)
        transports, enabled = downloads
        if "GAMES" not in enabled or not transports.intersection(
            {"nzb", "torrent", "magnet"}
        ):
            return 0
        if not await IndexerService(self.db).get_active_indexers():
            return 0

        sources = await browse_sources(self.db, None, "GAMES", downloads=downloads)
        games = sources.editions.ranked(ranked)
        missing = await self.db.scalars(
            select(MediaItem.guid).where(
                MediaItem.guid.in_(games),
                MediaItem.media_type == MediaType.GAMES,
                ~sources.condition(),
            )
        )
        return await search_dispatch.enqueue_due(self.db, missing.all())

    async def update_trending_games_list(self, provider: IGDB | None = None) -> dict:
        """Both scheduled and manual imports use a single ranked IGDB snapshot."""
        from streamarr.modules.metadata.services.metadata_refresh import MetadataService

        igdb = provider or await self._get_igdb()
        try:
            ranked = await igdb.get_trending_games()
        finally:
            if provider is None:
                await igdb.close()
                self._igdb = None

        if not ranked:
            await self.save_ranking(MediaType.GAMES, [])
            return {
                "status": "success",
                "message": "No trending items found",
                "imported_count": 0,
            }

        metadata = MetadataService(self.db)
        existing = dict(
            (
                await self.db.execute(
                    select(MediaExternalId.external_id, MediaItem)
                    .join(MediaItem, MediaExternalId.media_item_guid == MediaItem.guid)
                    .where(
                        MediaExternalId.provider == "igdb",
                        MediaItem.media_type == MediaType.GAMES,
                        MediaExternalId.external_id.in_([str(r["id"]) for r in ranked]),
                    )
                )
            )
            .tuples()
            .all()
        )
        items: list[UUID] = []
        created = 0
        missing = []
        for game in ranked:
            external_id = str(game["id"])
            details = IGDB.normalize_game(game)
            item = existing.get(external_id)
            if item is None:
                result = await metadata.import_media(
                    igdb,
                    external_id,
                    "igdb",
                    MediaType.GAMES,
                    prefetched=details,
                )
                if not result:
                    continue
                item = result.item
                created += int(result.created)
            elif not item.backdrop_path or not item.poster_path or not item.description:
                missing.append((item, details))
            items.append(item.guid)
        if missing:
            await metadata.fill_game_metadata(missing)
        if not items:
            return {
                "status": "success",
                "message": "No trending items found",
                "imported_count": 0,
            }

        delta = await self.save_ranking(MediaType.GAMES, items)
        await self.search_missing_games(items)
        return {
            "status": "success",
            "message": f"Successfully imported {created} trending items",
            "imported_count": created,
            "total_found": len(items),
            **delta,
        }
