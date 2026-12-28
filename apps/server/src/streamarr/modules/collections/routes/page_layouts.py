"""Shared defaults and account-specific pages for Home and library browsing."""

import hashlib
import json
import logging
import uuid
from itertools import zip_longest
from typing import Annotated, Any

from fastapi import (
    APIRouter,
    BackgroundTasks,
    HTTPException,
    Query,
    Request,
    Response,
    status,
)
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from redis.exceptions import RedisError
from sqlalchemy import ColumnElement, select
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.api.dependencies import (
    CurrentSuperuser,
    CurrentUser,
    DatabaseSession,
    UserPermissionsDep,
)
from streamarr.infrastructure.cache.control import (
    RENDER_CACHE_PREFIX,
    RENDER_STALE_PREFIX,
    clear_rendered_layout_cache,
)
from streamarr.infrastructure.cache.redis_client import get_redis
from streamarr.infrastructure.observability.metrics import (
    observe_layout_render,
    record_layout_cache_event,
)
from streamarr.modules.collections.models.list import List, ListVisibility
from streamarr.modules.collections.models.page_layout import (
    PageLayout,
    SectionType,
)
from streamarr.modules.collections.schemas.page_layout import (
    PageLayoutCreate,
    PageLayoutRead,
    PageLayoutRenderedRead,
    PageLayoutSummary,
    PageLayoutUpdate,
    PageSectionCreate,
    PageSectionRead,
    PageSectionUpdate,
    ReorderSectionsRequest,
)
from streamarr.modules.collections.services.favorite import FavoriteService
from streamarr.modules.collections.services.list import ListService
from streamarr.modules.collections.services.page_layout import PageLayoutService
from streamarr.modules.collections.services.page_selection import (
    card_ids,
    continue_ids,
    section_cards,
    selection_order,
    trim_mixed_lists,
)
from streamarr.modules.collections.services.personal_page import page_for_viewer
from streamarr.modules.libraries.models.library import Library
from streamarr.modules.libraries.services.catalog_availability import (
    BrowseSources,
    browse_sources,
    media_ids,
    visible_catalog,
)
from streamarr.modules.libraries.types.categories import category_for
from streamarr.modules.media.models.media import MediaItem, MediaType
from streamarr.modules.media.services.genre import GenreService
from streamarr.modules.media.services.media_access import (
    catalog_limit,
)
from streamarr.modules.media.services.media_visibility import (
    media_types_for_library,
    visibility_conditions,
)
from streamarr.modules.media.services.summaries import media_summaries
from streamarr.modules.playback.services.trailer_browse import browse_trailers
from streamarr.modules.search.schemas.search import SearchRequest
from streamarr.modules.search.services.local_queries import search_local_content
from streamarr.modules.search.services.local_search import LocalSearchService
from streamarr.modules.search.services.suggestion import SuggestionService

logger = logging.getLogger(__name__)

router = APIRouter()

# A live device or game companion may start after the rendered layout was cached.
# These hints only subtract items. All new cards still pass normal authorization.
ContinueHints = Annotated[
    list[uuid.UUID] | None,
    Query(
        max_length=40, description="Additional media IDs currently shown in Continue"
    ),
]

_LAYOUT_RENDER_CACHE_CONTROL = "private, max-age=60, stale-while-revalidate=600"
_RENDER_CACHE_TTL_SECONDS = 120
_RENDER_STALE_TTL_SECONDS = 1800
_TMDB_IMAGE_BASE = "https://image.tmdb.org/t/p"
_MAX_RENDERED_ITEMS = 100

_LIST_ITEM_TYPE_TO_MEDIA_TYPE = {
    "MOVIE": "MOVIES",
    "SHOW": "SHOWS",
    "GAME": "GAMES",
    "EPISODE": "EPISODES",
    "MUSIC": "MUSIC",
    "BOOK": "BOOKS",
    "AUDIOBOOK": "AUDIOBOOKS",
}


def _json_dump(data: Any) -> str:
    return json.dumps(
        jsonable_encoder(data),
        sort_keys=True,
        separators=(",", ":"),
    )


def _media_type_enum(value: str | MediaType | None) -> MediaType | None:
    if value is None:
        return None
    if isinstance(value, MediaType):
        return value
    try:
        return MediaType[str(value).upper()]
    except (KeyError, ValueError):
        return None


def _clamped_limit(
    value: Any, default: int = 20, maximum: int = _MAX_RENDERED_ITEMS
) -> int:
    try:
        return max(1, min(int(value or default), maximum))
    except (TypeError, ValueError):
        return default


def _section_type_value(section: PageSectionRead) -> str:
    section_type = section.section_type
    return section_type.value if hasattr(section_type, "value") else str(section_type)


def _layout_cache_key(
    layout: PageLayoutRead,
    scope: str,
    current_user,
    permissions,
) -> str:
    from streamarr.shared.age_rating import TitleFilter

    limit = catalog_limit(current_user, permissions)
    token = {
        "scope": scope,
        "inventory": 3,
        "layout_guid": str(layout.guid),
        "layout_updated_at": layout.updated_at.isoformat()
        if layout.updated_at
        else None,
        "sections": [row.model_dump(mode="json") for row in layout.sections],
        "user_guid": str(current_user.guid),
        "ui_language": getattr(current_user, "ui_language", None),
        "is_superuser": bool(getattr(current_user, "is_superuser", False)),
        "parental_max_age": limit.key() if isinstance(limit, TitleFilter) else limit,
        "allowed_libraries": sorted(
            getattr(permissions, "allowed_libraries", []) or []
        ),
    }
    return hashlib.sha256(_json_dump(token).encode("utf-8")).hexdigest()


def _payload_etag(payload: dict[str, Any]) -> str:
    return f'"{hashlib.sha256(_json_dump(payload).encode("utf-8")).hexdigest()}"'


async def _read_render_cache(prefix: str, key: str) -> dict[str, Any] | None:
    try:
        raw = await (await get_redis()).get(f"{prefix}{key}")
        if not raw:
            return None
        return json.loads(raw)
    except ValueError as exc:
        logger.debug("Failed to read page layout render cache: %s", exc)
        return None
    except RedisError as exc:
        logger.debug("Failed to read page layout render cache: %s", exc)
        return None


async def _write_render_cache(key: str, payload: dict[str, Any], etag: str) -> None:
    data = _json_dump({"payload": payload, "etag": etag})
    try:
        client = await get_redis()
        await client.setex(
            f"{RENDER_CACHE_PREFIX}{key}",
            _RENDER_CACHE_TTL_SECONDS,
            data,
        )
        await client.setex(
            f"{RENDER_STALE_PREFIX}{key}",
            _RENDER_STALE_TTL_SECONDS,
            data,
        )
    except RedisError as exc:
        logger.debug("Failed to write page layout render cache: %s", exc)


def _render_headers(etag: str, status_value: str) -> dict[str, str]:
    return {
        "Cache-Control": _LAYOUT_RENDER_CACHE_CONTROL,
        "ETag": etag,
        "X-Streamarr-Layout-Cache": status_value,
    }


def _list_accessible(list_obj: List, current_user) -> bool:
    if list_obj.visibility != ListVisibility.PRIVATE:
        return True
    return str(list_obj.owner_guid) == str(current_user.guid)


def _list_item_payload(entry) -> dict[str, Any] | None:
    if not entry.item_data:
        return None
    item = dict(entry.item_data)
    item_guid = item.get("guid") or entry.item_guid
    item["guid"] = str(item_guid)
    item_type = (
        entry.item_type.value
        if hasattr(entry.item_type, "value")
        else str(entry.item_type)
    )
    item.setdefault("type", item_type)
    item.setdefault(
        "media_type", _LIST_ITEM_TYPE_TO_MEDIA_TYPE.get(item_type, item_type)
    )
    return item


async def _render_list_items(
    service: ListService,
    list_obj: List,
    current_user,
    limit: int,
    media_type: str | None = None,
    catalog_filter: ColumnElement[bool] | None = None,
) -> list[dict[str, Any]]:
    if not _list_accessible(list_obj, current_user):
        return []

    friend_watchers_for_user = None
    if list_obj.update_source and list_obj.update_source.startswith(
        "rec:friends_watching:"
    ):
        friend_watchers_for_user = str(current_user.guid)

    entries, _total = await service.get_items_with_data(
        str(list_obj.guid),
        0,
        limit,
        language=getattr(current_user, "ui_language", None),
        friend_watchers_for_user=friend_watchers_for_user,
        library_type=media_type,
        catalog_filter=catalog_filter,
    )
    return [item for entry in entries if (item := _list_item_payload(entry))]


async def _render_list_section(
    db: DatabaseSession,
    section: PageSectionRead,
    current_user,
    media_type: str | None = None,
    catalog_filter: ColumnElement[bool] | None = None,
) -> dict[str, Any]:
    service = ListService(db, viewer=current_user)
    config = section.config or {}
    item_limit = _clamped_limit(config.get("max_items"), 20)
    prefix = config.get("list_update_source_prefix")

    if prefix:
        # A library can inherit Home's layout, but not its selection of sources.
        source = (
            f"{prefix}{media_type.lower()}"
            if media_type and prefix == "rec:for_you:"
            else None
        )
        max_rows = _clamped_limit(config.get("max_rows"), 3, 20)
        lists, _total = await service.get_all(
            skip=0,
            limit=1 if source else max_rows,
            owner_guid=str(current_user.guid),
            current_user_guid=str(current_user.guid),
            current_user_is_superuser=bool(
                getattr(current_user, "is_superuser", False)
            ),
            update_source=source,
            update_source_prefix=None if source else prefix,
        )
        summaries = await service.get_lists_with_item_types(lists)
        rendered_lists = []
        used: set[uuid.UUID] = set()
        for list_obj, summary in zip(lists, summaries, strict=False):
            available = catalog_filter
            if used:
                unseen = ~media_ids(db, used)
                available = unseen if available is None else available & unseen
            items = await _render_list_items(
                service, list_obj, current_user, item_limit, media_type, available
            )
            if items:
                used.update(card_ids(items))
                payload = summary.model_dump(mode="json")
                payload["items"] = items
                rendered_lists.append(payload)
        if prefix == "rec:for_you:":
            trim_mixed_lists(rendered_lists, item_limit)
        return {
            "rendered_prefix_lists": [
                group for group in rendered_lists if group["items"]
            ]
        }

    list_obj = None
    list_guid = config.get("list_guid")
    if list_guid:
        list_obj = await service.get_by_id(str(list_guid))
    elif config.get("list_update_source"):
        lists, _total = await service.get_all(
            skip=0,
            limit=1,
            owner_guid=str(current_user.guid),
            current_user_guid=str(current_user.guid),
            current_user_is_superuser=bool(
                getattr(current_user, "is_superuser", False)
            ),
            update_source=config["list_update_source"],
        )
        list_obj = lists[0] if lists else None

    if not list_obj or not _list_accessible(list_obj, current_user):
        return {"rendered_items": [], "rendered_list_guid": None}

    return {
        "rendered_items": await _render_list_items(
            service, list_obj, current_user, item_limit, media_type, catalog_filter
        ),
        "rendered_list_guid": list_obj.guid,
    }


def _search_payload(
    filters: dict[str, Any], media_type: str | None, limit: int
) -> dict[str, Any]:
    allowed_fields = SearchRequest.model_fields.keys()
    payload = {
        key: value
        for key, value in (filters or {}).items()
        if key in allowed_fields and value not in (None, "")
    }
    if not payload.get("media_type") and media_type:
        payload["media_type"] = media_type
    payload["per_page"] = limit
    payload["page"] = 1
    payload["search_type"] = (category_for(payload.get("media_type")) or "all").lower()
    return payload


async def _render_search_items(
    db: DatabaseSession,
    filters: dict[str, Any],
    media_type: str | None,
    current_user,
    permissions,
    limit: int,
    sources: BrowseSources,
) -> list[dict[str, Any]]:
    request = SearchRequest(**_search_payload(filters, media_type, limit))
    result = await search_local_content(
        db, request, current_user, permissions, sources=sources
    )
    return list(result.get("hits") or [])[:limit]


async def _render_latest_items(
    db: DatabaseSession,
    current_user,
    permissions,
    media_type: str | None,
    limit: int,
    catalog_filter: ColumnElement[bool],
) -> list[dict[str, Any]]:
    media_type_filter = (
        "MUSIC"
        if (media_type or "").upper() == "MUSIC"
        else _media_type_enum(media_type)
    )
    if media_type and media_type_filter is None:
        return []
    conditions = visibility_conditions(current_user, permissions, media_type_filter)
    items = await SuggestionService(db).latest([*conditions, catalog_filter], limit)
    summaries = await media_summaries(
        db, items, getattr(current_user, "ui_language", None)
    )
    return [summary.model_dump(mode="json") for summary in summaries]


async def _render_trailer_items(
    db: DatabaseSession,
    section: PageSectionRead,
    media_type: str | None,
    current_user,
    permissions,
    catalog_filter: ColumnElement[bool],
) -> list[dict[str, Any]]:
    config = section.config or {}
    if (media_type or "").upper() == "MUSIC":
        # MUSIC groups artists, albums and songs. It has no matching MediaType
        # and a None filter would return trailers from every other library.
        return []
    response = await browse_trailers(
        db,
        current_user,
        permissions,
        media_type=_media_type_enum(config.get("media_type") or media_type),
        search_term=(config.get("search_term") or None),
        skip=0,
        limit=_clamped_limit(config.get("max_items"), 20),
        catalog_filter=catalog_filter,
    )
    return [item.model_dump(mode="json") for item in response.items]


async def _render_favorite_items(
    db: DatabaseSession,
    section: PageSectionRead,
    media_type: str | None,
    current_user,
    catalog_filter: ColumnElement[bool] | None = None,
) -> list[dict[str, Any]]:
    config = section.config or {}
    limit = _clamped_limit(config.get("max_items"), 20)
    target_media_type = (media_type or config.get("media_type") or "").upper()
    response = await FavoriteService(db, viewer=current_user).list_favorites(
        current_user.guid,
        None,
        ui_language=getattr(current_user, "ui_language", None),
        library_type=target_media_type or None,
        catalog_filter=catalog_filter,
        limit=limit,
    )
    items = []
    for favorite in response.items:
        item = favorite.model_dump(mode="json")
        item["guid"] = item.get("media_item_guid") or item.get("guid")
        item["poster_path"] = item.get("poster_path") or item.get("poster_url")
        items.append(item)
    return items


async def _render_trending_items(
    db: DatabaseSession,
    media_type: str | None,
    current_user,
    catalog_filter: ColumnElement[bool] | None = None,
) -> list[dict[str, Any]]:
    sources = ["trending_movies", "trending_shows", "trending_games"]
    if media_type:
        source_by_type = {
            "MOVIES": "trending_movies",
            "SHOWS": "trending_shows",
            "GAMES": "trending_games",
        }
        sources = (
            [source_by_type[media_type.upper()]]
            if media_type.upper() in source_by_type
            else []
        )

    service = ListService(db, viewer=current_user)
    groups: list[list[dict[str, Any]]] = []
    for source in sources:
        lists, _total = await service.get_all(
            skip=0,
            limit=1,
            owner_guid=None,
            current_user_guid=str(current_user.guid),
            current_user_is_superuser=bool(
                getattr(current_user, "is_superuser", False)
            ),
            update_source=source,
        )
        if not lists:
            continue
        groups.append(
            await _render_list_items(
                service, lists[0], current_user, 10, media_type, catalog_filter
            )
        )
    # Keep provider ranking within each library. Concatenation filled all
    # twenty slots with movies and shows before a game could appear.
    return [item for row in zip_longest(*groups) for item in row if item is not None][
        :20
    ]


async def _render_section(
    db: DatabaseSession,
    section: PageSectionRead,
    media_type: str | None,
    current_user,
    permissions,
    catalog_filter: ColumnElement[bool],
    sources: BrowseSources,
) -> dict[str, Any]:
    section_type = _section_type_value(section)
    config = section.config or {}
    limit = _clamped_limit(config.get("max_items"), 20)

    # A row inherited from Home can narrow a library to a subtype, never switch libraries.
    configured = config.get("media_type") or (config.get("filters") or {}).get(
        "media_type"
    )
    if (
        media_type
        and configured
        and category_for(configured) != category_for(media_type)
    ):
        return {"rendered_items": []}

    if section_type == SectionType.ALL_GENRES.value:
        criteria = {"availability": "ready", **(config.get("filters") or {})}
        request = SearchRequest(**_search_payload(criteria, media_type, limit))
        genre_filters = LocalSearchService.catalog_filters(
            request=request,
            media_type_enum=None,
            user_guid=current_user.guid,
            max_age=None,
            allowed_media_types=None,
        )
        if (mode := genre_filters.pop("availability")) in ("local", "releases"):
            catalog_filter = catalog_filter & sources.condition(mode)
        groups = await GenreService(db).page_genres(
            catalog_filter,
            media_type=configured or media_type,
            filters=genre_filters,
            max_items=_clamped_limit(config.get("max_items_per_genre"), 10, 50),
        )
        return {"rendered_genres": groups}

    if section_type == SectionType.LATEST_ITEMS.value:
        items = await _render_latest_items(
            db,
            current_user,
            permissions,
            config.get("media_type") or media_type,
            limit,
            catalog_filter,
        )
        return {"rendered_items": items}

    hero = section_type == SectionType.HERO_CAROUSEL.value
    if hero and (media_type or "").upper() != "MUSIC":
        # The carousel skips slides without art. Do not lose those titles
        # from a later row that can show a placeholder instead.
        artwork = (MediaItem.poster_path != "") | (MediaItem.backdrop_path != "")
        sources = sources.restricted_to(artwork)
        catalog_filter = catalog_filter & artwork
    source_type = config.get("source_type")
    if section_type == SectionType.LIST.value or (
        hero
        and (
            source_type == "list"
            or config.get("list_guid")
            or config.get("list_update_source")
        )
    ):
        return await _render_list_section(
            db, section, current_user, media_type, catalog_filter
        )

    if section_type in {SectionType.DYNAMIC_SEARCH.value, SectionType.GENRE.value} or (
        hero and source_type == "dynamic_search"
    ):
        filters = dict(config.get("filters") or {})
        if section_type == SectionType.GENRE.value and config.get("genre_id"):
            filters["genre_id"] = config["genre_id"]
        items = await _render_search_items(
            db,
            filters,
            media_type,
            current_user,
            permissions,
            limit,
            sources,
        )
        return {"rendered_items": items}

    if hero:
        if (media_type or "").upper() == "MUSIC" and not source_type:
            # There is no trending feed for music. An album may be available via its tracks.
            albums = await _render_search_items(
                db,
                {"media_type": "ALBUMS", "sort_by": "created_at"},
                media_type,
                current_user,
                permissions,
                limit,
                sources,
            )
            return {"rendered_items": albums}
        items = await _render_trending_items(
            db, media_type, current_user, catalog_filter
        )
        return {"rendered_items": items[:limit]}
    if section_type == SectionType.FAVORITES.value:
        items = await _render_favorite_items(
            db, section, media_type, current_user, catalog_filter
        )
        return {"rendered_items": items}
    if section_type == SectionType.TRAILERS.value:
        items = await _render_trailer_items(
            db,
            section,
            media_type,
            current_user,
            permissions,
            catalog_filter,
        )
        return {"rendered_items": items}
    return {}


# Section types whose content is fetched server-side. If one of these
# renders empty for the current user, we drop it from the rendered
# payload so the client doesn't have to flicker through a "loading"
# state on a section that will end up hidden anyway.
_PRERENDERED_SECTION_TYPES: frozenset[str] = frozenset(
    {
        SectionType.LATEST_ITEMS.value,
        SectionType.DYNAMIC_SEARCH.value,
        SectionType.GENRE.value,
        SectionType.ALL_GENRES.value,
        SectionType.LIST.value,
        SectionType.HERO_CAROUSEL.value,
        SectionType.FAVORITES.value,
        SectionType.TRAILERS.value,
    }
)


def _section_has_content(section_payload: dict[str, Any]) -> bool:
    """True iff the rendered payload carries at least one item.

    Client-rendered section types are treated as "has content" here —
    the client-side pre-check in ``_client_section_will_be_empty`` is
    what actually drops them when applicable.
    """
    section_type = section_payload.get("section_type")
    if section_type not in _PRERENDERED_SECTION_TYPES:
        return True
    return any(section_cards(section_payload))


async def _client_section_will_be_empty(
    db: AsyncSession,
    section: PageSectionRead,
    media_type: str | None,
    current_user,
) -> bool:
    """Best-effort pre-flight check for client-rendered section types.

    Returns True when we can be confident the client component will
    end up with zero items and silently hide itself. Used to avoid the
    UX flicker of empty sections appearing and disappearing on first
    paint. False = unsure → let the client decide.
    """
    section_type = _section_type_value(section)
    if section_type == SectionType.CONTINUE_WATCHING.value:
        # Live games and upcoming episodes can appear without in-progress
        # history. Their client section hides the row when empty.
        if not media_type or media_type.upper() in {"GAMES", "SHOWS", "EPISODES"}:
            return False
        from streamarr.modules.playback.models.viewing_history import ViewingHistory

        stmt = (
            select(ViewingHistory.guid)
            .join(MediaItem, MediaItem.guid == ViewingHistory.media_item_guid)
            .where(ViewingHistory.is_current.is_(True))
            .where(ViewingHistory.user_guid == current_user.guid)
            .where(ViewingHistory.is_completed.is_(False))
            .where(ViewingHistory.progress_seconds > 0)
        )
        stmt = stmt.where(
            MediaItem.media_type.in_(media_types_for_library(media_type))
        ).limit(1)
        row = (await db.execute(stmt)).first()
        return row is None
    # Unknown section types: don't second-guess them.
    return False


async def _render_layout_payload(
    db: DatabaseSession,
    layout: PageLayout | PageLayoutRead,
    media_type: str | None,
    current_user,
    permissions,
    *,
    drop_empty: bool = True,
    continuing: list[uuid.UUID] | None = None,
) -> dict[str, Any]:
    if isinstance(layout, PageLayout):
        layout = page_for_viewer(layout, media_type, current_user)
    payload = layout.model_dump(mode="json", exclude={"sections"})
    sources = await browse_sources(
        db, catalog_limit(current_user, permissions), media_type
    )
    visible = await visible_catalog(db, current_user, permissions)
    used: set[uuid.UUID] = set()
    grouped = sources.grouped(db)
    rendered_sections = []
    dropped = 0
    for section in selection_order(layout):
        if drop_empty and not section.is_enabled:
            continue
        section_payload = section.model_dump(mode="json")
        section_payload["rendered_items"] = []
        section_payload["rendered_prefix_lists"] = []
        section_payload["rendered_list_guid"] = None
        if section.is_enabled:
            try:
                if section.section_type == SectionType.CONTINUE_WATCHING:
                    used.update(continuing or ())
                    used.update(
                        await continue_ids(
                            db,
                            section,
                            media_type,
                            current_user,
                            permissions,
                            visible & sources.condition(),
                        )
                    )
                else:
                    remaining = grouped.excluding(db, used)
                    section_payload.update(
                        await _render_section(
                            db,
                            section,
                            media_type,
                            current_user,
                            permissions,
                            visible & remaining.condition(),
                            remaining,
                        )
                    )
                    used.update(card_ids(section_cards(section_payload)))
            except Exception as exc:
                logger.warning(
                    "Failed to render page section %s (%s): %s",
                    section.guid,
                    _section_type_value(section),
                    exc,
                )
        if drop_empty and section.is_enabled:
            section_type = section_payload.get("section_type")
            is_prerendered = section_type in _PRERENDERED_SECTION_TYPES
            if is_prerendered and not _section_has_content(section_payload):
                dropped += 1
                continue
            if not is_prerendered and await _client_section_will_be_empty(
                db, section, media_type, current_user
            ):
                dropped += 1
                continue
        rendered_sections.append(section_payload)

    cards = [item for row in rendered_sections for item in section_cards(row)]
    await sources.label_cards(db, cards)
    payload["sections"] = sorted(rendered_sections, key=lambda row: row["order_index"])
    payload["cache_status"] = "fresh"
    # A missing recommendation alone says nothing about the whole catalog.
    if any(s.is_enabled for s in layout.sections) and not cards and not used:
        catalog = select(MediaItem.guid).where(visible)
        if media_type:
            catalog = catalog.where(
                MediaItem.media_type.in_(media_types_for_library(media_type))
            )
        any_title, any_source = (
            await db.execute(
                select(catalog.exists(), catalog.where(sources.condition()).exists())
            )
        ).one()
        payload["catalog_empty"] = not any_title
        payload["only_metadata"] = any_title and not any_source
    if dropped:
        payload["empty_sections_dropped"] = dropped
    return PageLayoutRenderedRead.model_validate(payload).model_dump(mode="json")


def _tmdb_variant_url(path: str, size: str) -> str:
    normalized = path if path.startswith("/") else f"/{path}"
    return f"{_TMDB_IMAGE_BASE}/{size}{normalized}"


def _artwork_url(value: Any, *, is_backdrop: bool = False) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    value = value.strip()
    if value.startswith("http://") or value.startswith("https://"):
        return value
    if value.startswith("/"):
        return _tmdb_variant_url(value, "w1280" if is_backdrop else "w500")
    return None


def _collect_artwork_urls_from_item(item: dict[str, Any], urls: list[str]) -> None:
    for key in ("poster_path", "poster_url", "cover_url"):
        if url := _artwork_url(item.get(key)):
            urls.append(url)
    if url := _artwork_url(item.get("backdrop_path"), is_backdrop=True):
        urls.append(url)
    if isinstance(item.get("media_item"), dict):
        _collect_artwork_urls_from_item(item["media_item"], urls)


def _collect_artwork_urls(payload: dict[str, Any]) -> list[str]:
    urls: list[str] = []
    for section in payload.get("sections") or []:
        for item in section.get("rendered_items") or []:
            if isinstance(item, dict):
                _collect_artwork_urls_from_item(item, urls)
        for rendered_list in section.get("rendered_prefix_lists") or []:
            for item in rendered_list.get("items") or []:
                if isinstance(item, dict):
                    _collect_artwork_urls_from_item(item, urls)

    return list(dict.fromkeys(urls))


async def _warm_rendered_artwork(urls: list[str]) -> None:
    from streamarr.modules.artwork.services.image_cache import warm_artwork_cache_urls

    await warm_artwork_cache_urls(urls, limit=50)


async def _render_layout_response(
    db: DatabaseSession,
    request: Request,
    background_tasks: BackgroundTasks,
    layout: PageLayout | None,
    scope: str,
    media_type: str | None,
    current_user,
    permissions,
    *,
    drop_empty: bool = True,
    continuing: list[uuid.UUID] | None = None,
) -> Response:
    if not layout:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Layout not found"
        )

    # ``drop_empty`` feeds the cache key so the drop=true and drop=false
    # responses don't share storage.
    scope_with_flag = (
        f"{scope}|library={media_type or ''}|drop_empty={int(bool(drop_empty))}"
    )
    page = page_for_viewer(layout, media_type, current_user)
    key = _layout_cache_key(page, scope_with_flag, current_user, permissions)
    if_none_match = request.headers.get("if-none-match")
    # Do not let transient client selections replace the ordinary cached page
    # or create unbounded cache variants for arbitrary query strings.
    cached = None if continuing else await _read_render_cache(RENDER_CACHE_PREFIX, key)
    if cached:
        record_layout_cache_event("hit")
        etag = cached.get("etag") or _payload_etag(cached["payload"])
        headers = _render_headers(etag, "hit")
        if if_none_match == etag:
            record_layout_cache_event("not_modified")
            return Response(status_code=304, headers=headers)
        return JSONResponse(content=cached["payload"], headers=headers)

    try:
        with observe_layout_render(scope, "miss"):
            payload = await _render_layout_payload(
                db,
                page,
                media_type,
                current_user,
                permissions,
                drop_empty=drop_empty,
                continuing=continuing,
            )
        if continuing:
            return JSONResponse(
                content=payload, headers={"Cache-Control": "private, no-store"}
            )
        etag = _payload_etag(payload)
        await _write_render_cache(key, payload, etag)
        record_layout_cache_event("miss")
        urls = _collect_artwork_urls(payload)
        if urls:
            background_tasks.add_task(_warm_rendered_artwork, urls)
        headers = _render_headers(etag, "miss")
        if if_none_match == etag:
            return Response(status_code=304, headers=headers)
        return JSONResponse(content=payload, headers=headers)
    except Exception:
        logger.exception("Failed to render page layout %s", layout.guid)
        stale = (
            None if continuing else await _read_render_cache(RENDER_STALE_PREFIX, key)
        )
        if stale:
            record_layout_cache_event("stale")
            etag = stale.get("etag") or _payload_etag(stale["payload"])
            payload = dict(stale["payload"])
            payload["cache_status"] = "stale"
            return JSONResponse(
                content=payload,
                headers=_render_headers(etag, "stale"),
            )
        raise


# ---------------------------------------------------------------------------
# Public endpoints (authenticated users)
# ---------------------------------------------------------------------------


_LAYOUT_CACHE_CONTROL = "private, no-store"


@router.get("/slug/{slug}", response_model=PageLayoutRead)
async def get_layout_by_slug(
    db: DatabaseSession,
    current_user: CurrentUser,
    response: Response,
    slug: str,
    defaults: bool = False,
):
    """Get an active page layout by slug (e.g. 'home')."""
    service = PageLayoutService(db)
    layout = await service.get_layout_by_slug(slug)
    if not layout:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Layout not found"
        )
    response.headers["Cache-Control"] = _LAYOUT_CACHE_CONTROL
    media_type = layout.library.type if layout.library and slug != "home" else None
    return page_for_viewer(layout, media_type, current_user, defaults=defaults)


@router.get("/slug/{slug}/rendered", response_model=PageLayoutRenderedRead)
async def get_rendered_layout_by_slug(
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
    request: Request,
    background_tasks: BackgroundTasks,
    slug: str,
    include_empty: bool = False,
    continuing: ContinueHints = None,
):
    """Get an active layout with section contents pre-rendered for fast first paint.

    Defaults to skipping sections that produced no content for this user.
    Pass ``?include_empty=true`` (e.g. from admin tooling) to keep them.
    """
    service = PageLayoutService(db)
    layout = await service.get_layout_by_slug(slug)
    media_type = (
        layout.library.type if layout and layout.library and slug != "home" else None
    )
    return await _render_layout_response(
        db,
        request,
        background_tasks,
        layout,
        f"slug:{slug}",
        media_type,
        current_user,
        permissions,
        drop_empty=not include_empty,
        continuing=continuing,
    )


@router.get("/library/{library_guid}", response_model=PageLayoutRead)
async def get_layout_for_library(
    db: DatabaseSession,
    current_user: CurrentUser,
    response: Response,
    library_guid: uuid.UUID,
    defaults: bool = False,
):
    """Get page layout for a library, falling back to default 'home' layout."""
    service = PageLayoutService(db)
    layout = await service.get_layout_for_library(library_guid)
    if not layout:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Layout not found"
        )
    response.headers["Cache-Control"] = _LAYOUT_CACHE_CONTROL
    media_type = await db.scalar(
        select(Library.type).where(Library.guid == library_guid)
    )
    if not media_type:
        # A definition can exist before a library is registered. It has no personal scope yet.
        return PageLayoutRead.model_validate(layout)
    return page_for_viewer(layout, media_type, current_user, defaults=defaults)


@router.get("/library/{library_guid}/rendered", response_model=PageLayoutRenderedRead)
async def get_rendered_layout_for_library(
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
    request: Request,
    background_tasks: BackgroundTasks,
    library_guid: uuid.UUID,
    include_empty: bool = False,
    continuing: ContinueHints = None,
):
    """Get a library layout with section contents pre-rendered.

    Empty sections are dropped by default; pass ``?include_empty=true``
    to surface them.
    """
    service = PageLayoutService(db)
    layout = await service.get_layout_for_library(library_guid)
    media_type = (
        layout.library.type
        if layout and layout.library and layout.library_guid == library_guid
        else await db.scalar(select(Library.type).where(Library.guid == library_guid))
    )
    if not media_type:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Library not found"
        )
    return await _render_layout_response(
        db,
        request,
        background_tasks,
        layout,
        f"library:{library_guid}",
        media_type,
        current_user,
        permissions,
        drop_empty=not include_empty,
        continuing=continuing,
    )


@router.get("/media-type/{media_type}", response_model=PageLayoutRead)
async def get_layout_for_media_type(
    db: DatabaseSession,
    current_user: CurrentUser,
    response: Response,
    media_type: str,
    defaults: bool = False,
):
    """Get page layout for a media type (e.g. 'movies', 'shows'), falling back to 'home' layout."""
    service = PageLayoutService(db)
    layout = await service.get_layout_for_media_type(media_type.upper())
    if not layout:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Layout not found"
        )
    response.headers["Cache-Control"] = _LAYOUT_CACHE_CONTROL
    return page_for_viewer(layout, media_type, current_user, defaults=defaults)


@router.get("/media-type/{media_type}/rendered", response_model=PageLayoutRenderedRead)
async def get_rendered_layout_for_media_type(
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
    request: Request,
    background_tasks: BackgroundTasks,
    media_type: str,
    include_empty: bool = False,
    continuing: ContinueHints = None,
):
    """Get a media-type layout with section contents pre-rendered.

    Empty sections are dropped by default; pass ``?include_empty=true``
    to surface them.
    """
    service = PageLayoutService(db)
    normalized_media_type = media_type.upper()
    layout = await service.get_layout_for_media_type(normalized_media_type)
    return await _render_layout_response(
        db,
        request,
        background_tasks,
        layout,
        f"media-type:{normalized_media_type}",
        normalized_media_type,
        current_user,
        permissions,
        drop_empty=not include_empty,
        continuing=continuing,
    )


# ---------------------------------------------------------------------------
# Admin endpoints (superuser only)
# ---------------------------------------------------------------------------


@router.get("", response_model=list[PageLayoutSummary])
async def list_layouts(
    db: DatabaseSession,
    current_user: CurrentSuperuser,
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=100),
):
    """List all page layouts (admin only)."""
    service = PageLayoutService(db)
    layouts, _total = await service.get_all_layouts(skip=skip, limit=limit)
    return [
        PageLayoutSummary(
            guid=layout.guid,
            name=layout.name,
            slug=layout.slug,
            library_guid=layout.library_guid,
            is_active=layout.is_active,
            section_count=len(layout.sections),
            created_at=layout.created_at,
            updated_at=layout.updated_at,
        )
        for layout in layouts
    ]


@router.post("", response_model=PageLayoutRead, status_code=status.HTTP_201_CREATED)
async def create_layout(
    db: DatabaseSession,
    current_user: CurrentSuperuser,
    data: PageLayoutCreate,
):
    """Create a new page layout (admin only)."""
    service = PageLayoutService(db)
    sections = [s.model_dump() for s in data.sections] if data.sections else None
    try:
        layout = await service.create_layout(
            name=data.name,
            slug=data.slug,
            library_guid=data.library_guid,
            is_active=data.is_active,
            sections=sections,
        )
    except ValueError as exc:
        msg = str(exc)
        if msg.startswith("slug_taken:"):
            existing_guid = msg.split(":", 1)[1]
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": "slug_taken",
                    "message": f"A layout with slug '{data.slug}' already exists.",
                    "existing_layout_guid": existing_guid,
                },
            ) from exc
        raise
    logger.info("Admin %s created page layout %s", current_user.guid, layout.guid)
    await clear_rendered_layout_cache("page_layout_changed")
    return layout


@router.get("/{layout_guid}", response_model=PageLayoutRead)
async def get_layout(
    db: DatabaseSession,
    current_user: CurrentSuperuser,
    layout_guid: uuid.UUID,
):
    """Get a specific page layout by GUID (admin only)."""
    service = PageLayoutService(db)
    layout = await service.get_layout_by_guid(layout_guid)
    if not layout:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Layout not found"
        )
    return layout


@router.put("/{layout_guid}", response_model=PageLayoutRead)
async def update_layout(
    db: DatabaseSession,
    current_user: CurrentSuperuser,
    layout_guid: uuid.UUID,
    data: PageLayoutUpdate,
):
    """Update a page layout (admin only)."""
    service = PageLayoutService(db)
    layout = await service.update_layout(
        layout_guid,
        name=data.name,
        slug=data.slug,
        library_guid=data.library_guid,
        is_active=data.is_active,
    )
    if not layout:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Layout not found"
        )
    logger.info("Admin %s updated page layout %s", current_user.guid, layout_guid)
    await clear_rendered_layout_cache("page_layout_changed")
    return layout


@router.delete("/{layout_guid}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_layout(
    db: DatabaseSession,
    current_user: CurrentSuperuser,
    layout_guid: uuid.UUID,
):
    """Delete a page layout (admin only)."""
    service = PageLayoutService(db)
    deleted = await service.delete_layout(layout_guid)
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Layout not found"
        )
    logger.info("Admin %s deleted page layout %s", current_user.guid, layout_guid)
    await clear_rendered_layout_cache("page_layout_changed")


# ---------------------------------------------------------------------------
# Section management (admin only)
# ---------------------------------------------------------------------------


@router.post(
    "/{layout_guid}/sections",
    response_model=PageSectionRead,
    status_code=status.HTTP_201_CREATED,
)
async def add_section(
    db: DatabaseSession,
    current_user: CurrentSuperuser,
    layout_guid: uuid.UUID,
    data: PageSectionCreate,
):
    """Add a section to a page layout (admin only)."""
    service = PageLayoutService(db)
    # Verify layout exists
    layout = await service.get_layout_by_guid(layout_guid)
    if not layout:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Layout not found"
        )

    section = await service.add_section(
        layout_guid=layout_guid,
        section_type=data.section_type,
        order_index=data.order_index,
        title=data.title,
        config=data.config,
        is_enabled=data.is_enabled,
    )
    logger.info(
        "Admin %s added section %s to layout %s",
        current_user.guid,
        section.guid,
        layout_guid,
    )
    await clear_rendered_layout_cache("page_layout_changed")
    return section


@router.put("/{layout_guid}/sections/{section_guid}", response_model=PageSectionRead)
async def update_section(
    db: DatabaseSession,
    current_user: CurrentSuperuser,
    layout_guid: uuid.UUID,
    section_guid: uuid.UUID,
    data: PageSectionUpdate,
):
    """Update a section in a page layout (admin only)."""
    service = PageLayoutService(db)
    section = await service.get_section_by_guid(section_guid)
    if not section or section.layout_guid != layout_guid:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Section not found"
        )

    updated = await service.update_section(
        section_guid,
        section_type=data.section_type,
        order_index=data.order_index,
        title=data.title,
        config=data.config,
        is_enabled=data.is_enabled,
    )
    logger.info(
        "Admin %s updated section %s in layout %s",
        current_user.guid,
        section_guid,
        layout_guid,
    )
    await clear_rendered_layout_cache("page_layout_changed")
    return updated


@router.delete(
    "/{layout_guid}/sections/{section_guid}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_section(
    db: DatabaseSession,
    current_user: CurrentSuperuser,
    layout_guid: uuid.UUID,
    section_guid: uuid.UUID,
):
    """Remove a section from a page layout (admin only)."""
    service = PageLayoutService(db)
    section = await service.get_section_by_guid(section_guid)
    if not section or section.layout_guid != layout_guid:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Section not found"
        )

    await service.delete_section(section_guid)
    logger.info(
        "Admin %s deleted section %s from layout %s",
        current_user.guid,
        section_guid,
        layout_guid,
    )
    await clear_rendered_layout_cache("page_layout_changed")


@router.put("/{layout_guid}/sections-order", response_model=PageLayoutRead)
async def reorder_sections(
    db: DatabaseSession,
    current_user: CurrentSuperuser,
    layout_guid: uuid.UUID,
    data: ReorderSectionsRequest,
):
    """Reorder sections within a page layout (admin only)."""
    service = PageLayoutService(db)
    layout = await service.reorder_sections(layout_guid, data.section_order)
    if not layout:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Layout not found"
        )
    await clear_rendered_layout_cache("page_layout_changed")
    return layout
