"""Library import orchestration for metadata-provider backed imports."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import delete as sa_delete
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.integrations.plugins import registry as plugin_registry
from streamarr.modules.collections.models.list import (
    List,
    ListItem,
    ListType,
    ListVisibility,
)
from streamarr.modules.collections.schemas.list import ListCreate
from streamarr.modules.collections.services.list import ListService
from streamarr.modules.libraries.services.library import LibraryService
from streamarr.modules.media.models.media import MediaItem, MediaType, media_genre_table
from streamarr.modules.media.services.media import MediaService
from streamarr.modules.metadata.services.metadata_refresh import (
    MediaImport,
    MetadataService,
)
from streamarr.modules.settings.services import store as settings_store

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class LibraryExternalImportResult:
    status: str
    message: str
    media_item_guid: UUID | None = None
    already_existed: bool = False


class LibraryImportError(Exception):
    """Expected import failure that can be translated to an HTTP response."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


@dataclass(frozen=True, slots=True)
class TrendingImportTarget:
    metadata_plugin_id: str
    fetch_method: str
    media_type: MediaType
    update_source: str
    item_type: str


class LibraryImportService:
    """Coordinates metadata imports without coupling the flow to FastAPI."""

    _movies = TrendingImportTarget(
        "tmdb", "get_trending_movies", MediaType.MOVIES, "trending_movies", "movie"
    )
    _shows = TrendingImportTarget(
        "tmdb", "get_trending_shows", MediaType.SHOWS, "trending_shows", "show"
    )
    _games = TrendingImportTarget(
        "igdb", "get_trending_games", MediaType.GAMES, "trending_games", "game"
    )
    _targets = {
        "movies": _movies,
        "movie": _movies,
        "shows": _shows,
        "show": _shows,
        "series": _shows,
        "games": _games,
        "game": _games,
    }

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def _target(
        self, library_guid: UUID, *, tmdb_only: bool = False
    ) -> TrendingImportTarget:
        library = await LibraryService(self.db).get_library(library_guid)
        if not library:
            raise LibraryImportError(404, f"Library with GUID {library_guid} not found")
        target = self._targets.get(library.type.lower())
        if tmdb_only and (not target or target.metadata_plugin_id != "tmdb"):
            raise LibraryImportError(
                400,
                f"Library type '{library.type}' not supported for TMDB import. "
                "Only movies and shows are supported.",
            )
        if not target:
            raise LibraryImportError(
                400, f"Trending import not supported for library type: {library.type}"
            )
        return target

    async def _trending_fetcher(self, target: TrendingImportTarget):
        metadata_plugin = await self._metadata_plugin(target.metadata_plugin_id)
        fetch_func = getattr(metadata_plugin, target.fetch_method, None)
        if not fetch_func:
            raise LibraryImportError(
                500,
                f"Method {target.fetch_method} not available on {target.metadata_plugin_id}",
            )
        return metadata_plugin, fetch_func

    async def _import_trending_batch(
        self,
        *,
        metadata_plugin,
        target: TrendingImportTarget,
        results: list[dict[str, Any]],
    ) -> tuple[list[MediaItem], int]:
        imported_items: list[MediaItem] = []
        imported_count = 0
        service = MetadataService(self.db)
        for item in results:
            if not item.get("id") or not (item.get("title") or item.get("name")):
                continue
            try:
                async with self.db.begin_nested():
                    if target.media_type == MediaType.GAMES:
                        result = await self._trending_game(item)
                    else:
                        result = await service.import_media(
                            metadata_plugin,
                            str(item["id"]),
                            target.metadata_plugin_id,
                            target.media_type,
                            sync_existing_shows=True,
                        )
                if result:
                    imported_items.append(result.item)
                    imported_count += int(result.created)
            except Exception:
                logger.exception("Failed to import trending item %s", item.get("id"))
        return imported_items, imported_count

    async def import_trending_items(self, library_guid: UUID) -> dict[str, Any]:
        target = await self._target(library_guid)
        metadata_plugin, fetch_func = await self._trending_fetcher(target)
        try:
            trending_data = await fetch_func()
            results = (
                trending_data.get("results", [])
                if isinstance(trending_data, dict)
                else trending_data
            )

            if not results:
                return {
                    "status": "success",
                    "message": "No trending items found",
                    "imported_count": 0,
                }

            trending_list = await self._get_or_create_trending_list(
                target.update_source
            )
            imported_items, imported_count = await self._import_trending_batch(
                metadata_plugin=metadata_plugin,
                target=target,
                results=results,
            )

            await self.db.commit()

            list_delta = await self._sync_trending_list(
                trending_list=trending_list,
                imported_items=imported_items,
                item_type=target.item_type,
            )
            await self.db.commit()

            return {
                "status": "success",
                "message": f"Successfully imported {imported_count} trending items",
                "imported_count": imported_count,
                "total_found": len(results),
                "list_guid": str(trending_list.guid),
                "items_added": list_delta["items_added"],
                "items_removed": list_delta["items_removed"],
            }
        except LibraryImportError:
            await self.db.rollback()
            raise
        except Exception as exc:
            await self.db.rollback()
            logger.error("Failed to fetch trending items: %s", exc)
            raise LibraryImportError(500, "Failed to fetch trending items") from exc
        finally:
            await metadata_plugin.close()

    @staticmethod
    def _external_import_result(
        media_item: MediaItem,
        media_type: MediaType,
        seasons_imported: int,
        episodes_imported: int,
    ) -> LibraryExternalImportResult:
        success_message = f"Successfully imported: {media_item.title}"
        if media_type == MediaType.SHOWS and seasons_imported > 0:
            success_message += (
                f" ({seasons_imported} seasons, {episodes_imported} episodes)"
            )
        logger.info(success_message)
        return LibraryExternalImportResult(
            status="success",
            message=success_message,
            media_item_guid=media_item.guid,
            already_existed=False,
        )

    async def import_by_external_id(
        self,
        library_guid: UUID,
        tmdb_id: str,
    ) -> LibraryExternalImportResult:
        target = await self._target(library_guid, tmdb_only=True)
        expected_type = target.media_type
        media_service = MediaService(self.db)
        existing = await media_service.get_by_external_id(
            provider="tmdb",
            external_id=tmdb_id,
            media_type=expected_type,
        )
        if existing:
            logger.info("Item with TMDB ID %s already exists", tmdb_id)
            return LibraryExternalImportResult(
                status="success",
                message=f"Item already exists in library: {existing.title}",
                media_item_guid=existing.guid,
                already_existed=True,
            )

        tmdb_plugin = await self._metadata_plugin("tmdb")
        try:
            result = await MetadataService(self.db).import_media(
                tmdb_plugin, tmdb_id, "tmdb", expected_type
            )
            if not result:
                raise LibraryImportError(404, f"No details found for TMDB ID {tmdb_id}")
            await self.db.commit()
            return self._external_import_result(
                result.item, expected_type, result.seasons, result.episodes
            )
        except LibraryImportError:
            await self.db.rollback()
            raise
        except Exception as exc:
            await self.db.rollback()
            logger.error(
                "Failed to import from TMDB ID %s: %s", tmdb_id, exc, exc_info=True
            )
            raise LibraryImportError(500, "Failed to import item") from exc
        finally:
            await tmdb_plugin.close()

    async def _metadata_plugin(self, metadata_plugin_id: str):
        plugin_class = plugin_registry.get_plugin_class(metadata_plugin_id)
        if not plugin_class:
            provider = metadata_plugin_id.upper()
            raise LibraryImportError(
                404,
                f"{provider} plugin not found",
            )

        try:
            plugin_config: dict[str, str] = {}
            if metadata_plugin_id == "tmdb":
                tmdb_api_key = await settings_store.get_tmdb_api_key(self.db)
                if not tmdb_api_key:
                    raise LibraryImportError(
                        500,
                        "TMDB API key not configured in system settings",
                    )
                plugin_config = {"api_key": tmdb_api_key}
            elif metadata_plugin_id == "igdb":
                client_id, client_secret = await settings_store.get_igdb_credentials(
                    self.db
                )
                if not client_id or not client_secret:
                    raise LibraryImportError(
                        500,
                        "IGDB credentials not configured in system settings",
                    )
                plugin_config = {
                    "client_id": client_id,
                    "client_secret": client_secret,
                }

            return plugin_class(**plugin_config)
        except LibraryImportError:
            raise
        except Exception as exc:
            logger.error(
                "Failed to initialize metadata plugin %s: %s",
                metadata_plugin_id,
                exc,
                exc_info=True,
            )
            provider = metadata_plugin_id.upper()
            raise LibraryImportError(
                500,
                f"Failed to initialize {provider} provider",
            ) from exc

    async def _get_or_create_trending_list(self, update_source: str) -> List:
        result = await self.db.execute(
            select(List).where(List.update_source == update_source)
        )
        trending_list = result.scalar_one_or_none()
        if trending_list:
            return trending_list

        list_name_map = {
            "trending_movies": "Trending Movies",
            "trending_shows": "Trending Shows",
            "trending_games": "Trending Games",
        }
        list_name = list_name_map.get(update_source, "Trending")
        trending_list = await ListService(self.db).create(
            ListCreate(
                name=list_name,
                description=f"Automatically updated {list_name.lower()} list",
                list_type=ListType.SYSTEM,
                visibility=ListVisibility.PUBLIC,
                update_source=update_source,
                is_active=True,
            ),
            owner_guid=None,
            commit=False,
        )
        logger.info("Created trending list: %s", trending_list.name)
        return trending_list

    async def _trending_game(self, details: dict[str, Any]) -> MediaImport:
        """IGDB trending results already contain the game details."""
        media = MediaService(self.db)
        external_id = str(details["id"])
        existing = await media.get_by_external_id("igdb", external_id, MediaType.GAMES)
        if existing:
            return MediaImport(existing, False)
        title = details.get("title") or details["name"]
        item = await media.create_media_item(
            media_type=MediaType.GAMES,
            title=title,
            description=details.get("overview") or details.get("summary"),
            poster_path=details.get("poster_path")
            or (details.get("cover") or {}).get("url"),
            release_date=MetadataService.parse_date(
                details.get("release_date") or details.get("first_release_date"),
            ),
            commit=False,
        )
        await media.add_external_id(
            media_item_guid=item.guid,
            provider="igdb",
            external_id=external_id,
            commit=False,
        )
        genres = details.get("genre_ids") or details.get("genres")
        if genres:
            await self.import_genres_for_media(item.guid, genres)
        return MediaImport(item, True)

    async def _sync_trending_list(
        self,
        *,
        trending_list: List,
        imported_items: list[MediaItem],
        item_type: str,
    ) -> dict[str, int]:
        current_items_result = await self.db.execute(
            select(ListItem).where(ListItem.list_guid == trending_list.guid)
        )
        current_items = current_items_result.scalars().all()
        current_by_media_guid = {str(item.item_guid): item for item in current_items}
        new_item_guids = {str(item.guid) for item in imported_items}

        items_to_remove = set(current_by_media_guid) - new_item_guids
        items_to_add = new_item_guids - set(current_by_media_guid)

        if items_to_remove:
            stale_list_item_guids = [
                current_by_media_guid[g].guid for g in items_to_remove
            ]
            await self.db.execute(
                sa_delete(ListItem).where(ListItem.guid.in_(stale_list_item_guids))
            )
            logger.info(
                "Removed %s stale items from trending list",
                len(stale_list_item_guids),
            )

        new_list_items = [
            ListItem(
                list_guid=trending_list.guid,
                item_type=item_type,
                item_guid=media_item.guid,
            )
            for media_item in imported_items
            if str(media_item.guid) in items_to_add
        ]
        if new_list_items:
            self.db.add_all(new_list_items)
            logger.info("Added %s items to trending list", len(new_list_items))

        trending_list.item_count = (
            len(current_items) - len(items_to_remove) + len(new_list_items)
        )
        return {
            "items_added": len(new_list_items),
            "items_removed": len(items_to_remove),
        }

    async def import_genres_for_media(
        self,
        media_item_guid: UUID,
        genre_data: list[Any],
    ) -> None:
        from streamarr.modules.media.models.genre import Genre

        insert_stmt = self._dialect_insert()

        for genre_info in genre_data:
            if isinstance(genre_info, dict):
                genre_id = genre_info.get("id")
                genre_name = genre_info.get("name")
            else:
                genre_id = genre_info
                genre_name = None

            if not genre_id:
                continue

            result = await self.db.execute(select(Genre).where(Genre.id == genre_id))
            genre = result.scalar_one_or_none()

            if not genre and genre_name:
                # SAVEPOINT: a genre that already exists under a different id
                # (or under that name) must not poison the import transaction.
                try:
                    async with self.db.begin_nested():
                        await self.db.execute(
                            insert_stmt(Genre)
                            .values(id=genre_id, name=genre_name)
                            .on_conflict_do_nothing(index_elements=["name"])
                        )
                except Exception as exc:
                    logger.debug("Genre %s could not be created: %s", genre_id, exc)

                result = await self.db.execute(
                    select(Genre).where(Genre.id == genre_id)
                )
                genre = result.scalar_one_or_none()

                if genre:
                    logger.info("Created genre: %s - %s", genre_id, genre_name)

            if genre is None:
                # Import paths that only see `genre_ids` (TMDB list responses)
                # have no name, so an unknown id cannot be created. Linking it
                # anyway violates media_genre.genre_id -> genre.id and aborts
                # the transaction, which used to take the whole import with it:
                # every following statement failed with InFailedSQLTransaction.
                logger.debug(
                    "Skipping genre %s for %s: unknown and no name to create it",
                    genre_id,
                    media_item_guid,
                )
                continue

            # SAVEPOINT again: a rejected link is not a reason to lose the item.
            try:
                async with self.db.begin_nested():
                    await self.db.execute(
                        insert_stmt(media_genre_table)
                        .values(media_item_guid=media_item_guid, genre_id=genre_id)
                        .on_conflict_do_nothing()
                    )
            except Exception as exc:
                logger.debug("Genre %s association error: %s", genre_id, exc)

    def _dialect_insert(self):
        bind = self.db.get_bind()
        if bind.dialect.name == "sqlite":
            from sqlalchemy.dialects.sqlite import insert

            return insert

        from sqlalchemy.dialects.postgresql import insert

        return insert
