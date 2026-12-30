"""Local database-backed search and browse helpers."""

import logging
import math
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.infrastructure.search.catalog import catalog_kinds
from streamarr.integrations.musicbrainz.provider import valid_mbid
from streamarr.modules.artwork.services.paths import card_logo_fields
from streamarr.modules.gaming.services.game_editions import GameEditions, game_editions
from streamarr.modules.libraries.services.catalog_availability import (
    BrowseSources,
    browse_sources,
    media_ids,
)
from streamarr.modules.libraries.services.library import (
    MEDIA_ITEM_SEARCH_LOAD_OPTIONS,
    LibraryService,
)
from streamarr.modules.libraries.services.library_filters import MediaFilters
from streamarr.modules.libraries.types.categories import category_for
from streamarr.modules.media.models.media import (
    INDEXED_MEDIA_TYPES,
    AvailabilityStatus,
    MediaItem,
    MediaType,
)
from streamarr.modules.media.services.media_visibility import media_types_for_library
from streamarr.modules.metadata.services.external_ids import extract_external_ids
from streamarr.modules.music.services.catalog import KINDS, PROVIDERS
from streamarr.modules.search.schemas.search import (
    SearchRequest,
    SearchSortBy,
    SearchType,
)
from streamarr.modules.users.services.permission import MEDIA_TYPE_TO_LIBRARY
from streamarr.shared.age_rating import CatalogLimit
from streamarr.shared.extra_data import load_extra_data

logger = logging.getLogger(__name__)

MUSIC_KINDS = {kind: name for name, kind in KINDS.items()}


def music_subtype(media_type: str | None) -> str | None:
    item = MediaType.__members__.get((media_type or "").strip().upper())
    return MUSIC_KINDS.get(item) if item else None


class LocalSearchService:
    """Search local media rows without provider or import side effects."""

    def __init__(self, db: AsyncSession, *, sources: BrowseSources | None = None):
        self.db = db
        self.sources = sources
        self._library_service = LibraryService(db)

    async def index_cards(
        self,
        request: SearchRequest,
        candidates: list[dict],
        allowed_libraries: list[str] | None,
    ) -> list[dict]:
        """Only return cards still present in the requested, permitted libraries."""
        kinds = catalog_kinds(request, allowed_libraries)
        ranked: dict[uuid.UUID, dict] = {}
        for candidate in candidates:
            try:
                guid = uuid.UUID(str(candidate["guid"]))
            except (KeyError, ValueError):
                continue
            ranked.setdefault(guid, candidate)
        if not ranked or not kinds:
            return []
        groups = GameEditions()
        if MediaType.GAMES in kinds and any(
            hit.get("type") == "games" for hit in ranked.values()
        ):
            groups = await game_editions(self.db, None)
            resolved: dict[uuid.UUID, dict] = {}
            for guid, hit in ranked.items():
                family = groups.by_guid.get(guid)
                resolved.setdefault(family.editions[0].guid if family else guid, hit)
            ranked = resolved
        rows = await self.db.scalars(
            select(MediaItem)
            .where(MediaItem.guid.in_(list(ranked)), MediaItem.media_type.in_(kinds))
            .options(*MEDIA_ITEM_SEARCH_LOAD_OPTIONS)
        )
        by_id = {item.guid: item for item in rows}
        hits = []
        for guid, candidate in ranked.items():
            item = by_id.get(guid)
            if item is None:
                continue
            card = self._to_search_hit(item)
            if card["type"] != candidate.get("type"):
                continue
            groups.label(guid, card)
            card["score"] = candidate["score"]
            hits.append(card)
        return hits

    async def _group_games(
        self, filters: MediaFilters, sources: BrowseSources | None, with_facets: bool
    ) -> GameEditions:
        kinds = filters.get("media_type")
        allowed = filters.get("allowed_media_types")
        if allowed is not None and MediaType.GAMES not in allowed:
            return GameEditions()
        if (
            not with_facets
            and kinds
            and MediaType.GAMES not in (kinds if isinstance(kinds, tuple) else (kinds,))
        ):
            return GameEditions()
        editions = (
            sources.editions
            if sources
            else await game_editions(self.db, filters.get("max_age"))
        )
        # Rendered layouts already have the page-wide exclusion predicate.
        if self.sources is None and (hidden := editions.folded()):
            rest = ~media_ids(self.db, hidden)
            existing = filters.get("catalog_filter")
            filters["catalog_filter"] = rest if existing is None else existing & rest
        if matches := editions.matching(filters.get("search_term")):
            filters["game_matches"] = matches
        return editions

    async def _inventory(
        self,
        request: SearchRequest,
        media_type: MediaType | None,
        filters: MediaFilters,
    ) -> BrowseSources | None:
        sources = self.sources
        max_age = filters.get("max_age")
        user_guid = filters.get("user_guid")
        if sources is None and request.availability in {
            "ready",
            "local",
            "releases",
            "none",
            "missing_favorites",
        }:
            sources = await browse_sources(
                self.db, max_age, None if request.with_facets else media_type
            )
        if sources is not None:
            mode = filters.pop("availability")
            # A saved page rule may narrow the available catalog, never invert it.
            if self.sources is not None and mode == "none":
                mode = "ready"
            if mode == "missing_favorites":
                condition = sources.missing_favorites(
                    user_guid, max_age, filters.get("allowed_media_types")
                )
                if self.sources is not None:
                    condition = condition & sources.condition()
                filters["catalog_filter"] = condition
            else:
                filters["catalog_filter"] = sources.condition(mode)
        return sources

    async def browse_local(
        self,
        request: SearchRequest,
        user_guid: uuid.UUID | None = None,
        max_age: CatalogLimit = None,
        allowed_libraries: list[str] | None = None,
    ) -> dict[str, Any]:
        """
        Browse local DB with filters and return results in SearchHit format.
        """
        offset = (request.page - 1) * request.per_page
        media_type_enum = await self._resolve_media_type(request)
        allowed_media_types = self._allowed_media_types(allowed_libraries)
        if request.media_type and not catalog_kinds(request):
            # A conflicting or unknown subtype must never broaden a DB fallback.
            allowed_media_types = []
        order_by, order_desc = self._order_by(request)

        filter_kwargs = self.catalog_filters(
            request=request,
            media_type_enum=media_type_enum,
            user_guid=user_guid,
            max_age=max_age,
            allowed_media_types=allowed_media_types,
        )

        sources = await self._inventory(request, media_type_enum, filter_kwargs)
        editions = await self._group_games(filter_kwargs, sources, request.with_facets)
        page: dict[str, Any] = {
            **filter_kwargs,
            "load_options": MEDIA_ITEM_SEARCH_LOAD_OPTIONS,
            "limit": request.per_page,
            "offset": offset,
            "order_by": order_by,
            "order_desc": order_desc,
        }
        counts = None
        if request.has_trailer:
            items, counts = await self._library_service.trailer_page(
                **page, with_facets=request.with_facets
            )
        else:
            items = await self._library_service.list_media_items(**page)
        if request.with_facets and counts is None:
            # Keep every type count when a tab is selected, while limiting
            # the reported page total to the requested media type(s).
            facets = filter_kwargs.copy()
            facets["media_type"] = None
            counts = await self._library_service.count_by_media_type(**facets)
        if counts is not None:
            selected = filter_kwargs.get("media_type")
            if isinstance(selected, tuple):
                total = sum(counts.get(kind, 0) for kind in selected)
            elif selected is not None:
                total = counts.get(selected, 0)
            else:
                total = sum(counts.values())
        elif len(items) < request.per_page and (not offset or items):
            total = offset + len(items)
        else:
            total = await self._library_service.count_media_items(**filter_kwargs)

        response: dict[str, Any] = {
            "hits": [self._to_search_hit(item) for item in items],
            "total": total,
            "page": request.page,
            "per_page": request.per_page,
            "total_pages": math.ceil(total / request.per_page)
            if request.per_page
            else 0,
            "query": request.query or "",
            "search_type": request.search_type.value,
            "took": 0,
            "source": "local",
            "provider": "database",
        }
        # Rendered layouts label all sections together in one batch.
        if sources is not None and self.sources is None:
            if request.availability == "none":
                for hit in response["hits"]:
                    hit["availability_status"] = AvailabilityStatus.UNKNOWN.value
            else:
                await sources.label_cards(
                    self.db,
                    response["hits"],
                    include_unavailable=request.availability == "missing_favorites",
                )
        if sources is None and editions.by_guid:
            for item, hit in zip(items, response["hits"], strict=True):
                editions.label(item.guid, hit)
        if request.with_facets and counts is not None:
            response["facets"] = {"types": self._type_facets(counts)}
        return response

    @staticmethod
    def _type_facets(counts: dict[MediaType, int]) -> list[dict[str, Any]]:
        facets = []
        for key in SearchType:
            if key == SearchType.ALL:
                continue
            count = sum(
                counts.get(kind, 0) for kind in media_types_for_library(key.value)
            )
            if count:
                facets.append({"key": key.value, "doc_count": count})
        return facets

    async def _resolve_media_type(self, request: SearchRequest) -> MediaType | None:
        """Resolve explicit or implied media type filters."""
        media_type_enum = self._media_type_from_string(request.media_type)

        if not media_type_enum and request.search_type != SearchType.ALL:
            search_type_map = {
                SearchType.MOVIES: MediaType.MOVIES,
                SearchType.SHOWS: MediaType.SHOWS,
                SearchType.GAMES: MediaType.GAMES,
                SearchType.MUSIC: MediaType.ARTISTS,
                SearchType.BOOKS: MediaType.BOOKS,
            }
            media_type_enum = search_type_map.get(request.search_type)

        # Platform filter implies games.
        if not media_type_enum and (request.platform_id or request.platform_ids):
            media_type_enum = MediaType.GAMES

        if not media_type_enum and request.library_guid:
            library = await self._library_service.get_library(request.library_guid)
            if library:
                media_type_enum = self._media_type_from_string(library.type)

        return media_type_enum

    @staticmethod
    def _media_type_from_string(media_type: str | None) -> MediaType | None:
        if not media_type:
            return None
        name = media_type.strip().upper()
        if name == "MUSIC":
            return MediaType.ARTISTS
        kind = MediaType.__members__.get(name)
        return kind if kind in INDEXED_MEDIA_TYPES else None

    @staticmethod
    def _allowed_media_types(
        allowed_libraries: list[str] | None,
    ) -> list[MediaType] | None:
        if allowed_libraries is None:
            return None

        allowed = set(allowed_libraries)
        return [
            media_type
            for media_type in MediaType
            if MEDIA_TYPE_TO_LIBRARY.get(media_type.value) in allowed
        ]

    @staticmethod
    def _order_by(request: SearchRequest) -> tuple[str, bool]:
        if request.sort_by == SearchSortBy.RELEVANCE:
            if request.list_guid or request.for_you:
                return "list", False
            if request.has_trailer:
                return "created_at", True
        order_by_map = {
            "_score": "title",
            "title.keyword": "title",
            "release_date": "year",
            "first_air_date": "year",
            "created_at": "created_at",
            "updated_at": "updated_at",
        }
        return order_by_map.get(
            request.sort_by.value, "title"
        ), request.sort_order.value == "desc"

    @staticmethod
    def catalog_filters(
        *,
        request: SearchRequest,
        media_type_enum: MediaType | None,
        user_guid: uuid.UUID | None,
        max_age: CatalogLimit,
        allowed_media_types: list[MediaType] | None,
    ) -> MediaFilters:
        explicit_subtype = bool(
            request.media_type
            and media_type_enum
            and category_for(media_type_enum) != request.media_type.strip().upper()
        )
        # A collection may explicitly contain an episode, album or track.
        # Expand the selected tab without including unlisted siblings.
        missing = request.availability == "missing_favorites"
        collection = not request.has_trailer and bool(
            request.list_guid or request.for_you or request.is_favorite or missing
        )
        include_music = not request.has_trailer and bool(
            (request.query or "").strip()
            or collection
            or music_subtype(request.media_type)
        )
        kinds: MediaType | tuple[MediaType, ...] | None = media_type_enum
        if collection and media_type_enum and not explicit_subtype:
            kinds = tuple(
                media_types_for_library(
                    category_for(media_type_enum) or media_type_enum.value
                )
            )
        elif (
            include_music
            and media_type_enum == MediaType.ARTISTS
            and not explicit_subtype
        ):
            kinds = tuple(MUSIC_KINDS)
        return {
            "media_type": kinds,
            "include_music_children": include_music,
            "genre_id": request.genre_id,
            "genre_ids": request.genre_ids,
            "genre_names": request.genres,
            "exclude_genre_ids": request.exclude_genre_ids,
            "exclude_genre_names": request.exclude_genres,
            "platform_id": request.platform_id,
            "platform_ids": request.platform_ids,
            "exclude_platform_ids": request.exclude_platform_ids,
            "top_level_only": not (
                collection or explicit_subtype or media_type_enum == MediaType.BOOKS
            ),
            "allowed_media_types": allowed_media_types,
            "availability": request.availability,
            "has_poster": request.has_poster,
            "has_backdrop": request.has_backdrop,
            "has_description": request.has_description,
            "is_favorite": None if missing else request.is_favorite,
            "is_played": request.is_played,
            "list_guid": request.list_guid,
            "for_you": request.for_you,
            "user_guid": user_guid,
            "person_guid": request.person_guid,
            "person_name": request.person_name,
            "exclude_person_guid": request.exclude_person_guid,
            "exclude_person_name": request.exclude_person_name,
            "search_term": (request.query or "").strip() or None,
            "title_only": request.has_trailer,
            "years": request.years,
            "exclude_years": request.exclude_years,
            "start_year": request.year_from,
            "end_year": request.year_to,
            "content_rating": request.content_rating,
            "exclude_content_ratings": request.exclude_content_ratings,
            "studio_name": request.studio_name,
            "container": request.container,
            "exclude_containers": request.exclude_containers,
            "max_age": max_age,
        }

    @classmethod
    def _to_search_hit(cls, item) -> dict[str, Any]:
        hit_type = (category_for(item.media_type) or item.media_type.value).lower()
        tmdb_id, igdb_id = extract_external_ids(item.external_ids)
        mbid = None
        if item.media_type in MUSIC_KINDS:
            mbid = next(
                (
                    ext.external_id
                    for ext in item.external_ids
                    if ext.provider == PROVIDERS[item.media_type]
                ),
                None,
            )
            if item.media_type == MediaType.SONGS:
                mbid = load_extra_data(item).get("musicbrainz_recording") or mbid

        return {
            "id": str(item.guid),
            "tmdb_id": tmdb_id,
            "igdb_id": igdb_id,
            "openlibrary_id": next(
                (
                    ext.external_id
                    for ext in item.external_ids
                    if ext.provider == "openlibrary"
                ),
                None,
            ),
            "igdb_group": str(load_extra_data(item).get("igdb_edition_of") or igdb_id)
            if igdb_id
            else None,
            "musicbrainz_id": valid_mbid(mbid) if mbid else None,
            "type": hit_type,
            "media_type": item.media_type.value,
            "music_type": MUSIC_KINDS.get(item.media_type),
            "score": 0.0,
            "title": item.title or "",
            "original_title": item.original_title,
            "description": item.description,
            "tagline": item.tagline,
            "poster_path": item.poster_path,
            **card_logo_fields(item),
            "backdrop_path": item.backdrop_path,
            "release_date": item.release_date.isoformat()
            if item.release_date
            else None,
            "first_air_date": (
                item.release_date.isoformat()
                if item.release_date and hit_type == SearchType.SHOWS
                else None
            ),
            "genres": [g.name for g in (item.genres or [])],
            "genre_ids": [g.id for g in (item.genres or [])],
            "created_at": item.created_at.isoformat() if item.created_at else None,
            "updated_at": item.updated_at.isoformat() if item.updated_at else None,
            "source": "local",
            "in_library": True,
            "availability_status": getattr(item, "availability_status", None),
            "library_id": None,
        }
