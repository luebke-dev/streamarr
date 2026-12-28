"""
Search Service - Provider-first search with local fallback.

This service implements a search strategy that:
1. First queries metadata providers (TMDB, IGDB, etc.)
2. Falls back to local database/Elasticsearch if provider is unavailable
3. Queues found items for metadata import
4. Only searches for media types that have active libraries
5. Uses Redis locks to prevent duplicate import queueing

``SearchService`` is a thin facade / orchestrator. Two responsibilities have
been extracted into mixins to keep this module focused on orchestration and
the shared client/DB/Redis state:

* :class:`streamarr.modules.search.services.provider_search.ProviderSearchMixin` — provider
  transforms and per-provider search calls.
* :class:`streamarr.modules.search.services.search_import_queue.SearchImportQueueMixin` — import
  locking, background import-queue dispatch and synchronous provider imports.

The public API is unchanged: ``SearchService`` and the module-level names
(``IMPORT_LOCK_PREFIX``, ``IMPORT_LOCK_TTL_SECONDS``, ``TRANSIENT_SEARCH_ERRORS``,
client classes …) remain importable from ``streamarr.modules.search.services.search``.
"""

import asyncio
import logging
import uuid
from collections import Counter
from collections.abc import Awaitable, Callable
from typing import Any

from sqlalchemy import or_, select, tuple_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from starlette.background import BackgroundTasks

from streamarr.infrastructure.search.elasticsearch import elasticsearch_service
from streamarr.integrations.igdb.provider import IGDB
from streamarr.integrations.musicbrainz.provider import MusicBrainz
from streamarr.integrations.tmdb.provider import TMDB
from streamarr.modules.gaming.services.game_editions import (
    GameEditions,
    edition_root,
    game_editions,
)
from streamarr.modules.libraries.models.library import Library
from streamarr.modules.libraries.services.library import MEDIA_ITEM_SEARCH_LOAD_OPTIONS
from streamarr.modules.libraries.services.library_filters import media_text_match
from streamarr.modules.media.models.media import (
    AvailabilityStatus,
    MediaExternalId,
    MediaItem,
    MediaType,
)
from streamarr.modules.metadata.services.metadata_refresh import (
    MetadataService,
    load_refresh_item,
)
from streamarr.modules.music.services import catalog
from streamarr.modules.search.schemas.search import SearchRequest, SearchType
from streamarr.modules.search.services.local_search import (
    MUSIC_KINDS,
    LocalSearchService,
    music_subtype,
)
from streamarr.modules.search.services.provider_search import (
    TRANSIENT_SEARCH_ERRORS,
    ProviderSearchMixin,
    catalog_section,
)
from streamarr.modules.search.services.search_import_queue import (
    IMPORT_LOCK_PREFIX,
    IMPORT_LOCK_TTL_SECONDS,
    ImportedItem,
    SearchImportQueueMixin,
)
from streamarr.modules.settings.services.store import SettingsService
from streamarr.shared.age_rating import CatalogLimit
from streamarr.shared.extra_data import load_extra_data

logger = logging.getLogger(__name__)

# Re-exported for backward compatibility (previously defined here).
__all__ = [
    "SearchService",
    "IMPORT_LOCK_PREFIX",
    "IMPORT_LOCK_TTL_SECONDS",
    "TRANSIENT_SEARCH_ERRORS",
]


type Preview = Callable[[dict[str, Any]], None]
type PreviewBatch = Callable[[list[dict]], Awaitable[bool]]


class SearchService(ProviderSearchMixin, SearchImportQueueMixin):
    """Service for unified search across metadata providers and local database."""

    def __init__(self, db: AsyncSession):
        self.db = db
        self._tmdb: TMDB | None = None
        self._igdb: IGDB | None = None
        self._musicbrainz: MusicBrainz | None = None
        self._settings_service = SettingsService(db)
        self._active_library_types: set[str] | None = None
        # The preview, import planner and final response share one request.
        self._known_items: dict[tuple[str, str, MediaType], str | None] = {}

    # ── Generic client helper ────────────────────────────────────────────

    async def _get_or_create_client(
        self,
        cache_attr: str,
        load_credentials,
        factory,
        label: str,
    ):
        """
        Generic helper for cached client initialisation.

        Args:
            cache_attr: Instance attribute name used as cache (e.g. "_tmdb").
            load_credentials: Async callable returning credentials.
                              May return a single value or a tuple.
            factory: Callable that receives unpacked credentials and returns a
                     client instance.
            label: Human-readable name for log messages.

        Returns:
            The cached or newly-created client, or None when credentials
            are missing.
        """
        cached = getattr(self, cache_attr)
        if cached is not None:
            return cached

        creds = await load_credentials()

        # Normalise: single value -> tuple, tuple stays tuple
        if not isinstance(creds, tuple):
            creds = (creds,)

        if not all(creds):
            logger.debug("%s credentials not configured, skipping", label)
            return None

        logger.debug("Creating %s client", label)
        client = factory(*creds)
        setattr(self, cache_attr, client)
        return client

    async def _get_tmdb_client(self) -> TMDB | None:
        """Get or create TMDB client with API key from settings."""
        return await self._get_or_create_client(
            cache_attr="_tmdb",
            load_credentials=self._settings_service.get_tmdb_api_key,
            factory=lambda api_key: TMDB(api_key=api_key),
            label="TMDB",
        )

    async def _get_igdb_client(self) -> IGDB | None:
        """Get or create IGDB client with credentials from settings."""
        return await self._get_or_create_client(
            cache_attr="_igdb",
            load_credentials=self._settings_service.get_igdb_credentials,
            factory=lambda cid, csec: IGDB(client_id=cid, client_secret=csec),
            label="IGDB",
        )

    async def _get_musicbrainz_client(
        self, *, general: bool = False
    ) -> MusicBrainz | None:
        if self._musicbrainz is None:
            if (
                general
                and await self._settings_service.get(
                    "plugin.musicbrainz.include_global_search"
                )
                is not True
            ):
                return None
            if await self._settings_service.get("plugin.musicbrainz.disabled") is True:
                return None
            language = None
            if (
                await self._settings_service.get(
                    "plugin.musicbrainz.artist_biographies"
                )
                is True
            ):
                language = (
                    await self._settings_service.get(
                        "metadata.preferred_language", "de"
                    )
                    or "en"
                )
            self._musicbrainz = MusicBrainz(
                include_global_search=general,
                artist_biographies=bool(language),
                preferred_language=language if isinstance(language, str) else "en",
            )
        if general and not self._musicbrainz.include_global_search:
            return None
        return self._musicbrainz

    # ── Active-library helpers ───────────────────────────────────────────

    async def _get_active_library_types(self) -> set[str]:
        """
        Get the set of media types that have active (enabled) libraries.

        Returns:
            set[str]: Set of active library types (e.g., {"MOVIES", "SHOWS"})
        """
        if self._active_library_types is not None:
            return self._active_library_types

        result = await self.db.execute(
            select(Library.type).where(Library.enabled == True).distinct()  # noqa: E712
        )
        self._active_library_types = {row[0].upper() for row in result.fetchall()}

        logger.debug("Active library types: %s", self._active_library_types)
        return self._active_library_types

    async def _should_search_movies(self, search_type: SearchType) -> bool:
        """Check if movies should be included in search."""
        if search_type in (
            SearchType.SHOWS,
            SearchType.GAMES,
            SearchType.MUSIC,
            SearchType.BOOKS,
        ):
            return False
        active_types = await self._get_active_library_types()
        return "MOVIES" in active_types

    async def _should_search_shows(self, search_type: SearchType) -> bool:
        """Check if shows should be included in search."""
        if search_type in (
            SearchType.MOVIES,
            SearchType.GAMES,
            SearchType.MUSIC,
            SearchType.BOOKS,
        ):
            return False
        active_types = await self._get_active_library_types()
        return "SHOWS" in active_types

    async def _should_search_games(self, search_type: SearchType) -> bool:
        """Check if games should be included in search."""
        if search_type in (
            SearchType.MOVIES,
            SearchType.SHOWS,
            SearchType.MUSIC,
            SearchType.BOOKS,
        ):
            return False
        active_types = await self._get_active_library_types()
        return "GAMES" in active_types

    async def _should_search_music(self, search_type: SearchType) -> bool:
        """Check if music should be included in search."""
        if search_type in (
            SearchType.MOVIES,
            SearchType.SHOWS,
            SearchType.GAMES,
            SearchType.BOOKS,
        ):
            return False
        active_types = await self._get_active_library_types()
        return "MUSIC" in active_types

    async def _should_search_books(self, search_type: SearchType) -> bool:
        """Check if books should be included in search."""
        if search_type in (
            SearchType.MOVIES,
            SearchType.SHOWS,
            SearchType.GAMES,
            SearchType.MUSIC,
        ):
            return False
        active_types = await self._get_active_library_types()
        return "BOOKS" in active_types

    async def browse_local(
        self,
        request: SearchRequest,
        user_guid: uuid.UUID | None = None,
        max_age: CatalogLimit = None,
        allowed_libraries: list[str] | None = None,
    ) -> dict[str, Any]:
        """Browse local DB through the side-effect-free local search service."""
        from streamarr.modules.search.services.local_search import LocalSearchService

        return await LocalSearchService(self.db).browse_local(
            request,
            user_guid=user_guid,
            max_age=max_age,
            allowed_libraries=allowed_libraries,
        )

    async def search_lists(self, query: str, user_guid) -> list[dict]:
        """Apply the same list visibility rules to names and media results."""
        from streamarr.modules.collections.models.list import List, ListItem

        result = await self.db.execute(
            select(List)
            .where(
                List.name.icontains(query, autoescape=True),
                List.deleted_at.is_(None),
                List.is_active,
                List.visible_to(user_guid),
            )
            .options(selectinload(List.owner))
            .order_by(List.item_count.desc())
            .limit(10)
        )
        lists = result.scalars().all()

        # Get item_types for each list
        list_guids = [lst.guid for lst in lists]
        item_types_map: dict[str, list[str]] = {}
        if list_guids:
            types_result = await self.db.execute(
                select(ListItem.list_guid, ListItem.item_type)
                .where(ListItem.list_guid.in_(list_guids))
                .distinct()
            )
            for row in types_result.all():
                guid_str = str(row[0])
                if guid_str not in item_types_map:
                    item_types_map[guid_str] = []
                item_types_map[guid_str].append(row[1])

        return [
            {
                "guid": str(lst.guid),
                "name": lst.name,
                "description": lst.description,
                "list_type": lst.list_type.value
                if hasattr(lst.list_type, "value")
                else str(lst.list_type),
                "visibility": lst.visibility.value
                if hasattr(lst.visibility, "value")
                else str(lst.visibility),
                "owner_name": f"{lst.owner.first_name} {lst.owner.last_name}".strip()
                if lst.owner
                else None,
                "item_count": lst.item_count,
                "like_count": lst.like_count,
                "poster_path": lst.poster_path,
                "item_types": item_types_map.get(str(lst.guid), []),
            }
            for lst in lists
        ]

    @staticmethod
    def _resolve_hit_provider(hit: dict, fallback_type: "SearchType | None" = None):
        """
        Resolve a search hit to (external_id, provider, type_str, media_type).

        Returns a tuple or None when the external_id is missing.
        Requires ``from streamarr.modules.media.models.media import MediaType`` at call site;
        imports are done lazily so the helper stays cheap when unused.
        """
        from streamarr.modules.media.models.media import MediaType

        hit_type = hit.get("type", fallback_type)

        if hit_type == SearchType.BOOKS:
            external_id = hit.get("openlibrary_id")
            return (
                (external_id, "openlibrary", "BOOKS", MediaType.BOOKS)
                if external_id
                else None
            )

        if hit_type == SearchType.GAMES:
            external_id = hit.get("igdb_id")
            return (
                (external_id, "igdb", "GAMES", MediaType.GAMES) if external_id else None
            )

        if hit_type == SearchType.MUSIC:
            music_type = hit.get("music_type", "album")
            if mbid := hit.get("musicbrainz_id"):
                kind = catalog.KINDS.get(music_type)
                return (
                    (str(mbid), catalog.PROVIDERS[kind], "MUSIC", kind)
                    if kind
                    else None
                )
            return None

        # TMDB-backed (movies / shows)
        external_id = hit.get("tmdb_id")
        if hit_type == SearchType.MOVIES:
            return (
                (external_id, "tmdb", "MOVIES", MediaType.MOVIES)
                if external_id
                else None
            )
        return (external_id, "tmdb", "SHOWS", MediaType.SHOWS) if external_id else None

    @staticmethod
    def _parse_date(date_str: str | None, fmt: str = "%Y-%m-%d", label: str = "date"):
        """Parse a date string to a date object or None."""
        if not date_str:
            return None
        from datetime import datetime as dt

        try:
            return dt.strptime(date_str, fmt).date()
        except (ValueError, TypeError):
            logger.debug("Invalid %s: %s", label, date_str)
            return None

    async def close(self):
        """Clean up resources."""
        if self._tmdb:
            await self._tmdb.close()
            self._tmdb = None
        if self._igdb:
            await self._igdb.close()
            self._igdb = None
        if self._musicbrainz:
            await self._musicbrainz.close()
            self._musicbrainz = None
        if self._redis:
            await self._redis.close()
            self._redis = None

    async def search(
        self,
        request: SearchRequest,
        queue_import: bool = True,
        allowed_libraries: list[str] | None = None,
        *,
        background_tasks: BackgroundTasks | None = None,
        on_preview: Preview | None = None,
    ) -> dict[str, Any]:
        """
        Search for media items using metadata providers with local fallback.

        Args:
            request: Search request parameters
            queue_import: If True, queue found items for metadata import

        Returns:
            dict: Search results with hits, total count, and metadata
        """
        provider_results = None
        try:
            # Try metadata provider first
            provider_results = await self._search_provider(
                request, allowed_libraries, on_preview
            )

            if provider_results and provider_results.get("hits"):
                if queue_import:
                    await self._queue_imports(
                        provider_results["hits"],
                        request.search_type,
                        background_tasks=background_tasks,
                    )
                return provider_results

        except TRANSIENT_SEARCH_ERRORS as e:
            logger.warning(
                "Metadata provider search failed, falling back to local: %s", e
            )

        if request.search_type == SearchType.MUSIC:
            # The video and book search index cannot answer music queries.
            local = await self.browse_local(
                request, allowed_libraries=allowed_libraries
            )
        else:
            local = self._filter_results_by_allowed_libraries(
                await self._search_local(request), allowed_libraries
            )
        if provider_results and provider_results.get("partial"):
            local.update(partial=True, errors=provider_results["errors"])
        return local

    async def _installed_games(self, query: str) -> list[dict]:
        return await self._available_hits(query, (MediaType.GAMES,))

    async def _available_hits(
        self, query: str, kinds: tuple[MediaType, ...]
    ) -> list[dict]:
        """Include playable titles without external IDs in the provider result set."""
        music = any(kind in MUSIC_KINDS for kind in kinds)
        groups = GameEditions() if music else await game_editions(self.db, None)
        match = media_text_match(
            query.strip(), title_only=not music, include_music_children=music
        )
        if found := groups.matching(query.strip()):
            match = or_(match, MediaItem.guid.in_(found))
        rows = await self.db.scalars(
            select(MediaItem)
            .where(
                MediaItem.media_type.in_(kinds),
                MediaItem.availability_status == AvailabilityStatus.AVAILABLE,
                match,
            )
            .options(*MEDIA_ITEM_SEARCH_LOAD_OPTIONS)
            .order_by(MediaItem.title.asc(), MediaItem.guid)
        )
        hits = []
        hidden = groups.folded()
        for item in rows:
            if item.guid not in hidden:
                hit = LocalSearchService._to_search_hit(item)
                groups.label(item.guid, hit)
                hits.append(hit)
        return hits

    @staticmethod
    def _merge_games(installed: list[dict], hits: list[dict]) -> list[dict]:
        """One card per explicit IGDB family, retaining all IDs for metadata import."""
        names = {
            h["title"].strip().casefold() for h in installed if not h.get("igdb_id")
        }
        packages = {n for hit in hits for n in hit.get("bundled_by", ())}
        result: list[dict] = []
        families: dict[str, dict] = {}
        candidates = [*installed, *hits]
        parents = {
            str(hit["igdb_id"]): str(hit["igdb_group"])
            for hit in candidates
            if hit.get("igdb_id")
            and hit.get("igdb_group")
            and str(hit["igdb_id"]) != str(hit["igdb_group"])
        }
        for hit in candidates:
            if hit.get("type") != SearchType.GAMES:
                result.append(hit)
                continue
            if hit.get("is_bundle") and hit.get("igdb_id") in packages:
                continue
            if (
                not hit.get("in_library")
                and (hit.get("title") or "").strip().casefold() in names
            ):
                continue
            identity = str(hit.get("igdb_id") or hit.get("igdb_group") or "")
            group = edition_root(identity, parents)
            if not group:
                result.append(hit)
                continue
            if group not in families:
                families[group] = {**hit, "igdb_group": group, "edition_ids": []}
                result.append(families[group])
            entry = families[group]
            if identity == group and hit.get("title"):
                entry["title"] = hit["title"]
            for number in [group, identity, *hit.get("edition_ids", ())]:
                if str(number).isdecimal() and int(number) not in entry["edition_ids"]:
                    entry["edition_ids"].append(int(number))
        return result

    async def _search_provider(
        self,
        request: SearchRequest,
        allowed_libraries: list[str] | None = None,
        on_preview: Preview | None = None,
    ) -> dict[str, Any] | None:
        """Search enabled metadata providers for active, accessible libraries."""
        if not request.query or not request.query.strip():
            return None

        search_flags = await self._provider_search_flags(
            request.search_type,
            allowed_libraries,
        )
        if not any(search_flags.values()):
            logger.info("No active libraries for requested search types")
            return self._no_active_provider_result(request)

        installed = (
            await self._installed_games(request.query) if search_flags["games"] else []
        )
        music = (
            await self._available_hits(request.query, tuple(MUSIC_KINDS))
            if search_flags["music"]
            else []
        )
        try:
            tmdb, igdb = await self._provider_clients(search_flags)

            music_tasks = (
                await self._musicbrainz_tasks(request) if search_flags["music"] else {}
            )
            tasks = self._provider_tasks(
                request, search_flags=search_flags, tmdb=tmdb, igdb=igdb
            )
            tasks.update(music_tasks)

            # Interactive clients already have a preview. Leave room before
            # the HTTP deadline to deliver the other providers on a timeout.
            # Single-response clients still need a fast path for playable hits.
            budget = 8 if on_preview else 2 if installed or music else None
            if budget:
                tasks = {
                    key: job
                    if key.startswith("musicbrainz_")
                    and request.search_type == SearchType.MUSIC
                    else asyncio.wait_for(job, timeout=budget)
                    for key, job in tasks.items()
                }

            async def show_ready(ready: list[dict]) -> bool:
                if not on_preview:
                    return False
                combined = self._combine_hits(
                    ready, installed, music, allowed_libraries
                )
                preview = self._provider_response(request, combined)
                if not preview["hits"]:
                    return False
                preview["hits"] = await self.enrich_with_library_status(
                    preview["hits"][:12]
                )
                on_preview(preview)
                return True

            hits, errors = await self._collect_provider_results(
                tasks, show_ready if on_preview and request.page == 1 else None
            )
            hits = self._combine_hits(hits, installed, music, allowed_libraries)
            if (
                not hits
                and not tmdb
                and not search_flags["music"]
                and not search_flags["books"]
            ):
                logger.warning(
                    "No provider clients available, skipping provider search"
                )
                return None

            return self._provider_response(request, hits, errors)

        except TRANSIENT_SEARCH_ERRORS as e:
            logger.error("TMDB search error: %s", e)
            if installed or music:
                return self._provider_response(
                    request, self._combine_hits([], installed, music, allowed_libraries)
                )
            return None

    def _combine_hits(
        self,
        hits: list[dict],
        installed: list[dict],
        music: list[dict],
        allowed_libraries: list[str] | None,
    ) -> list[dict]:
        if installed or any(hit.get("type") == SearchType.GAMES for hit in hits):
            hits = self._merge_games(installed, hits)
        if music:
            known = {
                (hit.get("music_type"), str(hit["musicbrainz_id"]))
                for hit in music
                if hit.get("musicbrainz_id")
            }
            hits = music + [
                hit
                for hit in hits
                if (hit.get("music_type"), str(hit.get("musicbrainz_id"))) not in known
            ]
        return self._filter_hits_by_allowed_libraries(hits, allowed_libraries)

    async def _provider_search_flags(
        self,
        search_type: SearchType,
        allowed_libraries: list[str] | None,
    ) -> dict[str, bool]:
        flags = {
            "movies": await self._should_search_movies(search_type),
            "shows": await self._should_search_shows(search_type),
            "games": await self._should_search_games(search_type),
            "music": await self._should_search_music(search_type),
            "books": await self._should_search_books(search_type),
        }
        if allowed_libraries is None:
            return flags

        allowed = set(allowed_libraries)
        return {
            "movies": flags["movies"] and "movies" in allowed,
            "shows": flags["shows"] and "series" in allowed,
            "games": flags["games"] and "games" in allowed,
            "music": flags["music"] and "music" in allowed,
            "books": flags["books"] and "books" in allowed,
        }

    @staticmethod
    def _no_active_provider_result(request: SearchRequest) -> dict[str, Any]:
        return {
            "hits": [],
            "total": 0,
            "page": request.page,
            "per_page": request.per_page,
            "total_pages": 0,
            "query": request.query,
            "search_type": request.search_type,
            "took": 0,
            "source": "provider",
            "provider": "tmdb",
            "message": "No active libraries for the requested media types",
        }

    async def _provider_clients(self, search_flags: dict[str, bool]):
        # Credential reads use one AsyncSession. Only the HTTP calls can run concurrently.
        tmdb = (
            await self._get_tmdb_client()
            if search_flags["movies"] or search_flags["shows"]
            else None
        )
        igdb = await self._get_igdb_client() if search_flags["games"] else None
        return tmdb, igdb

    async def _musicbrainz_tasks(self, request: SearchRequest) -> dict[str, Any]:
        if not request.query:
            return {}
        brainz = await self._get_musicbrainz_client(
            general=request.search_type != SearchType.MUSIC
            and (request.media_type or "").upper() != "MUSIC"
        )
        if brainz is None:
            return {}
        requested = music_subtype(request.media_type)
        return {
            f"musicbrainz_{kind}": catalog.search_music(brainz, request.query, kind)
            for kind in ((requested,) if requested else catalog.KINDS)
        }

    def _provider_tasks(
        self,
        request: SearchRequest,
        *,
        search_flags: dict[str, bool],
        tmdb,
        igdb,
    ) -> dict[str, Any]:
        tasks: dict[str, Any] = {}
        language = getattr(tmdb, "language", None)
        if not isinstance(language, str):
            language = None
        if tmdb and search_flags["movies"]:
            tasks["tmdb_movies"] = catalog_section(
                "tmdb_movies",
                request,
                lambda: self._search_tmdb_movies(tmdb, request),
                language,
            )
        if tmdb and search_flags["shows"]:
            tasks["tmdb_shows"] = catalog_section(
                "tmdb_shows",
                request,
                lambda: self._search_tmdb_shows(tmdb, request),
                language,
            )
        if igdb and search_flags["games"]:
            tasks["igdb_games"] = catalog_section(
                "igdb_games", request, lambda: self._search_igdb_games(igdb, request)
            )
        if search_flags["books"]:
            tasks["openlibrary_books"] = catalog_section(
                "openlibrary_books",
                request,
                lambda: self._search_openlibrary_books(request),
            )
        return tasks

    async def _collect_provider_results(
        self,
        tasks: dict[str, Any],
        preview: PreviewBatch | None = None,
    ) -> tuple[list[dict], list[str]]:
        """Emit at most one useful preview. Preserve provider order for ties in the final ranking."""
        if not tasks:
            return [], []
        running = {label: asyncio.create_task(job) for label, job in tasks.items()}
        try:
            if preview and len(running) > 1:
                await self._preview_while_waiting(running, preview)
            results = await asyncio.gather(*running.values(), return_exceptions=True)
        except BaseException:
            for task in running.values():
                if not task.done():
                    task.cancel()
            await asyncio.gather(*running.values(), return_exceptions=True)
            raise

        hits: list[dict] = []
        errors: list[str] = []
        for label, result in zip(running, results, strict=True):
            if isinstance(result, TRANSIENT_SEARCH_ERRORS):
                logger.warning("Provider search %s unavailable: %s", label, result)
                errors.append(label)
            elif isinstance(result, BaseException):
                raise result
            elif result and result.get("error"):
                logger.warning(
                    "Provider search %s returned error: %s", label, result["error"]
                )
                errors.append(label)
            elif result:
                hits.extend(result.get("hits", []))
        return hits, errors

    @staticmethod
    async def _preview_while_waiting(
        running: dict[str, asyncio.Task], preview: PreviewBatch
    ) -> None:
        pending = set(running.values())
        while pending:
            _, pending = await asyncio.wait(
                pending, return_when=asyncio.FIRST_COMPLETED
            )
            if not pending:
                return
            # Combine close arrivals (e.g. movies and shows). Never wait extra
            # for a preview when the full response is already available.
            _, pending = await asyncio.wait(pending, timeout=0.045)
            if not pending:
                return
            ready = []
            for task in running.values():
                if task.done() and not task.cancelled() and task.exception() is None:
                    result = task.result()
                    if result and not result.get("error"):
                        ready.extend(result.get("hits", []))
            if ready and await preview(ready):
                return

    @staticmethod
    def _sort_provider_hits(request: SearchRequest, hits: list[dict]) -> None:
        """Order provider hits in place according to the requested sort.

        Providers return their own relevance order, so anything other than
        relevance has to be applied here — the local paths do it in SQL/ES.
        Sort keys the provider payload does not carry (created_at, updated_at)
        leave the relevance order untouched rather than sorting on nothing.
        """
        sort_by = request.sort_by.value
        descending = request.sort_order.value == "desc"

        if sort_by == "_score":
            if request.search_type == SearchType.ALL:
                hits.sort(key=lambda hit: hit.get("score", 0), reverse=True)
            hits.sort(key=lambda hit: hit.get("source") != "local")
            return

        if sort_by == "title.keyword":
            hits.sort(
                key=lambda hit: (hit.get("title") or "").casefold(), reverse=descending
            )
            return

        if sort_by in ("release_date", "first_air_date"):

            def hit_date(hit: dict) -> str:
                return hit.get("release_date") or hit.get("first_air_date") or ""

            # Sort by date, then push undated hits to the end — a stable sort
            # keeps the date order intact, and undated hits land last in both
            # directions instead of clumping at the top as empty strings.
            hits.sort(key=hit_date, reverse=descending)
            hits.sort(key=lambda hit: not hit_date(hit))

    @staticmethod
    def _provider_response(
        request: SearchRequest,
        hits: list[dict],
        errors: list[str] | None = None,
    ) -> dict[str, Any]:
        SearchService._sort_provider_hits(request, hits)

        # Facets are counted over every hit the providers returned, *before* the
        # media-type filter below narrows them — otherwise picking one type tab
        # would zero out the counts of all the others.
        facets = None
        if request.with_facets:
            counts = Counter(str(hit.get("type")) for hit in hits if hit.get("type"))
            facets = {
                "types": [
                    {"key": key, "doc_count": count}
                    for key, count in sorted(counts.items(), key=lambda kv: -kv[1])
                ]
            }

        if request.media_type:
            wanted = request.media_type.strip().lower()
            subtype = music_subtype(wanted)
            if subtype:
                hits = [hit for hit in hits if hit.get("music_type") == subtype]
            else:
                hits = [
                    hit for hit in hits if str(hit.get("type", "")).lower() == wanted
                ]

        total = len(hits)
        start_idx = (request.page - 1) * request.per_page
        end_idx = start_idx + request.per_page
        response: dict[str, Any] = {
            "hits": hits[start_idx:end_idx],
            "total": total,
            "page": request.page,
            "per_page": request.per_page,
            "total_pages": (total + request.per_page - 1) // request.per_page,
            "query": request.query,
            "search_type": request.search_type,
            "took": 0,
            "source": "provider",
            "provider": "tmdb",
        }
        if facets is not None:
            response["facets"] = facets
        if hits and all(hit.get("source") == "local" for hit in hits):
            response.update(source="local", provider="database")
        if errors:
            response["partial"] = True
            response["errors"] = errors
        return response

    @staticmethod
    def _filter_hits_by_allowed_libraries(
        hits: list[dict],
        allowed_libraries: list[str] | None,
    ) -> list[dict]:
        """Return only the hits for libraries the current user can access."""
        if allowed_libraries is None:
            return hits

        type_to_library = {
            SearchType.MOVIES.value: "movies",
            SearchType.SHOWS.value: "series",
            SearchType.GAMES.value: "games",
            SearchType.MUSIC.value: "music",
            SearchType.BOOKS.value: "books",
        }
        allowed = set(allowed_libraries)
        return [
            hit for hit in hits if type_to_library.get(str(hit.get("type"))) in allowed
        ]

    @staticmethod
    def _filter_results_by_allowed_libraries(
        results: dict[str, Any],
        allowed_libraries: list[str] | None,
    ) -> dict[str, Any]:
        """Remove hits for libraries the current user cannot access."""
        if allowed_libraries is None or not isinstance(results, dict):
            return results

        original = results.get("hits", [])
        hits = SearchService._filter_hits_by_allowed_libraries(
            original, allowed_libraries
        )
        removed = len(original) - len(hits)

        filtered = dict(results)
        filtered["hits"] = hits
        filtered["total"] = max(0, (results.get("total") or len(original)) - removed)
        per_page = filtered.get("per_page") or len(hits) or 1
        filtered["total_pages"] = (filtered["total"] + per_page - 1) // per_page
        return filtered

    async def _search_local(self, request: SearchRequest) -> dict[str, Any]:
        """Fall back to local Elasticsearch search."""
        try:
            if request.search_type == SearchType.MOVIES:
                result = await elasticsearch_service.search_movies(request)
            elif request.search_type == SearchType.SHOWS:
                result = await elasticsearch_service.search_shows(request)
            else:
                result = await elasticsearch_service.search_all(request)

            # Mark results as from local source
            if isinstance(result, dict):
                # Older indices also store the GUID and genres in Elasticsearch
                # form. Restore the API type before applying library permissions.
                for hit in result.get("hits", []):
                    suffix = hit.get("_index", "").rsplit("_", 1)[-1]
                    kind = {
                        "movies": SearchType.MOVIES,
                        "shows": SearchType.SHOWS,
                        "books": SearchType.BOOKS,
                    }.get(suffix, request.search_type)
                    if kind not in (
                        SearchType.MOVIES,
                        SearchType.SHOWS,
                        SearchType.BOOKS,
                    ):
                        continue
                    hit.setdefault("type", kind)
                    if hit.get("guid"):
                        hit.setdefault("id", hit["guid"])
                    if kind == SearchType.BOOKS:
                        hit.setdefault(
                            "openlibrary_id",
                            (hit.get("external_ids") or {}).get("openlibrary_id"),
                        )
                    if hit.get("genres") and isinstance(hit["genres"][0], dict):
                        hit["genres"] = [
                            genre["name"]
                            for genre in hit["genres"]
                            if genre.get("name")
                        ]
                result["source"] = "local"
                result["provider"] = "elasticsearch"

            return result

        except TRANSIENT_SEARCH_ERRORS as e:
            logger.error("Local search error: %s", e)
            # Return empty results on failure
            return {
                "hits": [],
                "total": 0,
                "page": request.page,
                "per_page": request.per_page,
                "total_pages": 0,
                "query": request.query,
                "search_type": request.search_type,
                "took": 0,
                "source": "local",
                "provider": "elasticsearch",
                "error": str(e),
            }

    async def _queue_imports(
        self,
        hits: list[dict],
        search_type: SearchType,
        *,
        background_tasks: BackgroundTasks | None = None,
    ) -> None:
        """Plan imports alongside library enrichment. Never access the DB after responding."""
        try:
            active = await self._get_active_library_types()
            candidates = {}
            for hit in hits:
                resolved = self._resolve_hit_provider(hit, fallback_type=search_type)
                if not resolved:
                    continue
                external_id, provider, library, kind = resolved
                # Music is imported only when the user explicitly opens it.
                if library == "MUSIC" or library not in active:
                    continue
                ids = hit.get("edition_ids", ()) if kind == MediaType.GAMES else ()
                if not hit.get("in_library"):
                    candidates[(provider, str(external_id), kind)] = (
                        SearchType(library.lower()),
                        external_id,
                    )
                for edition in ids:
                    candidates[(provider, str(edition), kind)] = (
                        SearchType.GAMES,
                        edition,
                    )

            if not candidates:
                return
            known = await self._library_status_lookup(list(candidates))
            pending = [job for key, job in candidates.items() if not known.get(key)]
            if not pending:
                return
            if background_tasks is None:
                await self._dispatch_pending(pending)
            else:
                background_tasks.add_task(self._dispatch_pending, pending)
        except Exception as exc:
            logger.warning("Could not check metadata imports: %s", exc)

    async def enrich_with_library_status(self, hits: list[dict]) -> list[dict]:
        """Enrich search results with library status (presence of a local row).

        Replaces the previous N+1 — one ``SELECT MediaItem JOIN MediaExternalId``
        per hit — with a single batched query keyed on
        ``(provider, external_id, media_type)``. For a typical 50-hit result
        set that's 1 round-trip instead of 50.
        """
        if not hits:
            return hits

        keys, hit_keys = self._library_status_keys(hits)
        if not keys:
            return hits

        try:
            lookup = await self._library_status_lookup(keys)
        except Exception as e:
            logger.warning("Batched library-status enrichment failed: %s", e)
            return hits

        self._apply_library_status(hits, hit_keys, lookup)
        return hits

    def _library_status_keys(
        self,
        hits: list[dict],
    ) -> tuple[list[tuple[str, str, Any]], list[tuple[str, str, Any] | None]]:
        keys: list[tuple[str, str, Any]] = []
        hit_keys: list[tuple[str, str, Any] | None] = []
        for hit in hits:
            resolved = self._resolve_hit_provider(hit)

            if not resolved:
                hit_keys.append(None)
                continue

            external_id, provider, _type_str, media_type = resolved
            key = (provider, str(external_id), media_type)
            keys.append(key)
            hit_keys.append(key)
        return keys, hit_keys

    async def _library_status_lookup(
        self,
        keys: list[tuple[str, str, MediaType]],
    ) -> dict[tuple[str, str, MediaType], str | None]:
        """Resolve new external IDs in one query, including misses in the request cache."""
        missing = set(keys).difference(self._known_items)
        if missing:
            # The composite foreign key already enforces the owning item's type.
            identity = (
                MediaExternalId.provider,
                MediaExternalId.external_id,
                MediaExternalId.media_type,
            )
            result = await self.db.execute(
                select(*identity, MediaExternalId.media_item_guid).where(
                    tuple_(*identity).in_(missing)
                )
            )
            found = {
                (provider, ext_id, kind): str(guid)
                for provider, ext_id, kind, guid in result.all()
            }
            self._known_items.update((key, found.get(key)) for key in missing)
        return self._known_items

    @staticmethod
    def _apply_library_status(
        hits: list[dict],
        hit_keys: list[tuple[str, str, Any] | None],
        lookup: dict[tuple[str, str, MediaType], str | None],
    ) -> None:
        for hit, key in zip(hits, hit_keys, strict=True):
            if key is None:
                continue
            guid = lookup.get(key)
            if guid:
                hit["in_library"] = True
                hit["id"] = guid

    # ── Public import entry point ───────────────────────────────────────

    async def refresh_artist(self, item: MediaItem) -> bool | None:
        """Refresh one identified artist. None means another import owns the lock."""
        if (
            item.media_type != MediaType.ARTISTS
            or not await self._active_library_exists("MUSIC")
        ):
            return False
        ids = {
            link.external_id
            for link in item.external_ids
            if link.provider == catalog.ARTIST
        }
        if len(ids) != 1:
            return False
        artist_id = ids.pop()
        if not await self._acquire_import_lock("ARTISTS", artist_id):
            return None
        try:
            brainz = await self._get_musicbrainz_client()
            if not brainz:
                return False
            return bool(
                await catalog.MusicCatalog(self.db, brainz).artist(
                    artist_id, existing=item
                )
            )
        finally:
            await self._release_import_lock("ARTISTS", artist_id)

    async def _open_music_release(
        self,
        provider: str,
        external_id: str,
        album_mbid: str | None,
        release_mbid: str | None,
    ) -> ImportedItem | None:
        brainz = await self._get_musicbrainz_client()
        if not brainz:
            return None
        importer = catalog.MusicCatalog(self.db, brainz)
        if provider == catalog.ALBUM:
            item = await importer.album(external_id)
        elif album_mbid and release_mbid:
            item = await importer.album(
                album_mbid, recording=external_id, edition=release_mbid
            )
        else:
            return None
        return {"guid": str(item.guid), "library_guid": None} if item else None

    @staticmethod
    async def _queue_artist_refresh(guid: str) -> None:
        from streamarr.modules.metadata.tasks import refresh_media_item_metadata

        try:
            await refresh_media_item_metadata.kiq(guid)
        except Exception as exc:
            # The artist is already committed. A later selection can retry.
            logger.warning(
                "Cannot enqueue artist metadata for %s (%s)", guid, type(exc).__name__
            )

    async def get_or_import_item(
        self,
        tmdb_id: int | None = None,
        igdb_id: int | None = None,
        media_type_str: str = "",
        openlibrary_id: str | None = None,
        musicbrainz_id: str | None = None,
        album_mbid: str | None = None,
        release_mbid: str | None = None,
    ) -> ImportedItem | None:
        """
        Get a media item from the local DB or import it synchronously from a provider.

        Args:
            tmdb_id: TMDB ID of the item (for movies/shows)
            igdb_id: IGDB ID of the item (for games)
            musicbrainz_id: artist, release group or recording MBID
            openlibrary_id: Open Library work ID for books
            media_type_str: "MOVIES", "SHOWS", "GAMES", or "MUSIC"

        Returns:
            dict with guid and library_guid, or None on failure
        """
        type_upper = media_type_str.upper()
        media_type, external_id, provider = self._resolve_import_target(
            type_upper=type_upper,
            tmdb_id=tmdb_id,
            igdb_id=igdb_id,
            musicbrainz_id=musicbrainz_id,
            openlibrary_id=openlibrary_id,
        )

        if not external_id:
            logger.error("No external ID provided for %s import", type_upper)
            return None

        existing = await self._existing_imported_item(
            media_type=media_type,
            provider=provider,
            external_id=external_id,
        )
        if existing and media_type == MediaType.ARTISTS:
            # Opening the parent of an imported album can be the first time
            # this artist's discography has been requested.
            artist = await load_refresh_item(self.db, uuid.UUID(existing["guid"]))
            if artist and "release_groups" not in load_extra_data(artist):
                await self._queue_artist_refresh(existing["guid"])
        if existing:
            logger.info(
                "%s %s already in library, returning existing item",
                provider,
                external_id,
            )
            return existing

        if not await self._active_library_exists(type_upper):
            logger.error(
                "No active library for %s, cannot import %s %s",
                type_upper,
                provider,
                external_id,
            )
            return None

        # A recording selection materializes an album. Serialize selections
        # of that same album regardless of which search result was opened.
        lock_type = (
            "ALBUMS" if provider in {catalog.RECORDING, catalog.ALBUM} else type_upper
        )
        lock_id = album_mbid if provider == catalog.RECORDING else external_id
        if not lock_id:
            return None
        if not await self._acquire_import_lock(lock_type, lock_id):
            logger.info(
                "Import already in progress for %s %s, returning existing if present",
                provider,
                external_id,
            )
            return await self._existing_imported_item(
                media_type=media_type,
                provider=provider,
                external_id=external_id,
            )

        refresh_guid = None
        try:
            if media_type == MediaType.ARTISTS:
                brainz = await self._get_musicbrainz_client()
                if not brainz:
                    return None
                artist = await catalog.MusicCatalog(self.db, brainz).artist(
                    str(external_id), defer_large=True
                )
                if not artist:
                    return None
                if "release_groups" not in load_extra_data(artist):
                    refresh_guid = str(artist.guid)
                return {"guid": str(artist.guid), "library_guid": None}
            if provider in (catalog.RECORDING, catalog.ALBUM):
                return await self._open_music_release(
                    provider, str(external_id), album_mbid, release_mbid
                )
            return await self._import_external_item(
                type_upper=type_upper,
                media_type=media_type,
                provider=provider,
                external_id=external_id,
            )
        except IntegrityError:
            logger.info(
                "Concurrent import created %s %s, returning existing item",
                provider,
                external_id,
            )
            await self.db.rollback()
            return await self._existing_imported_item(
                media_type=media_type,
                provider=provider,
                external_id=external_id,
            )
        except Exception as e:
            logger.error(
                "Synchronous import failed for %s %s: %s",
                provider,
                external_id,
                e,
            )
            await self.db.rollback()
            return None
        finally:
            await self._release_import_lock(lock_type, lock_id)
            if refresh_guid:
                await self._queue_artist_refresh(refresh_guid)

    @staticmethod
    def _resolve_import_target(
        *,
        type_upper: str,
        tmdb_id: int | None,
        igdb_id: int | None,
        openlibrary_id: str | None = None,
        musicbrainz_id: str | None = None,
    ) -> tuple[MediaType, int | str | None, str]:
        kind = MediaType.__members__.get(
            "ALBUMS" if type_upper == "MUSIC" else type_upper
        )
        if kind in catalog.PROVIDERS:
            return kind, musicbrainz_id, catalog.PROVIDERS[kind]
        type_map: dict[str, tuple] = {
            "BOOKS": (MediaType.BOOKS, openlibrary_id, "openlibrary"),
            "GAMES": (MediaType.GAMES, igdb_id, "igdb"),
            "MOVIES": (MediaType.MOVIES, tmdb_id, "tmdb"),
        }
        return type_map.get(type_upper, (MediaType.SHOWS, tmdb_id, "tmdb"))

    async def _existing_imported_item(
        self,
        *,
        media_type: MediaType,
        provider: str,
        external_id: int | str,
    ) -> ImportedItem | None:
        result = await self.db.execute(
            select(MediaItem.guid)
            .join(MediaExternalId)
            .where(MediaExternalId.external_id == str(external_id))
            .where(MediaExternalId.provider == provider)
            .where(MediaItem.media_type == media_type)
            .limit(1)
        )
        row = result.first()
        return {"guid": str(row[0]), "library_guid": None} if row else None

    async def _active_library_exists(self, type_upper: str) -> bool:
        library_type = (
            "MUSIC"
            if type_upper in ("ALBUMS", "ARTISTS", "SONGS", "MUSIC")
            else type_upper
        )
        lib_result = await self.db.execute(
            select(Library.guid)
            .where(Library.type.ilike(library_type))
            .where(Library.enabled == True)  # noqa: E712
            .limit(1)
        )
        return lib_result.scalar_one_or_none() is not None

    async def _import_external_item(
        self,
        *,
        type_upper: str,
        media_type: MediaType,
        provider: str,
        external_id: int | str,
    ) -> ImportedItem | None:
        if media_type == MediaType.BOOKS:
            from streamarr.modules.libraries.services.book_import import (
                BookImportService,
            )

            book = await BookImportService(self.db).import_book(str(external_id))
            if book:
                return {"guid": book["guid"], "library_guid": None}
            return await self._existing_imported_item(
                media_type=media_type, provider=provider, external_id=external_id
            )
        plugin: TMDB | IGDB | None
        if media_type in (MediaType.MOVIES, MediaType.SHOWS):
            plugin = await self._get_tmdb_client()
        elif media_type == MediaType.GAMES:
            plugin = await self._get_igdb_client()
        else:
            return None
        if not plugin:
            return None
        result = await MetadataService(self.db).import_media(
            plugin, str(external_id), provider, media_type, include_seasons=False
        )
        media_item = result.item if result else None
        if not media_item:
            return None

        await self.db.commit()
        logger.info(
            "Synchronously imported %s %s %s -> %s",
            type_upper,
            provider,
            external_id,
            media_item.guid,
        )
        if type_upper == "SHOWS":
            await self._queue_show_import(media_item.guid, int(external_id))
        return {"guid": str(media_item.guid), "library_guid": None}

    @staticmethod
    async def _queue_show_import(media_item_guid, external_id: int) -> None:
        from streamarr.modules.metadata.tasks import import_show

        await import_show.kiq(external_id)
        logger.info("Queued show import for %s (TMDB %s)", media_item_guid, external_id)
