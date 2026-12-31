"""
Unified Media API Endpoints

Provides a single set of endpoints for all media types (movies, shows, games, music, books).
Uses MediaType parameter to filter and handle different content types.
"""

import json
import logging
import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Response
from pydantic import BaseModel
from sqlalchemy.exc import MultipleResultsFound

from streamarr.api.clients import CatalogCaller, limited
from streamarr.api.dependencies import (
    CurrentSuperuser,
    CurrentUser,
    DatabaseSession,
    UserPermissionsDep,
)
from streamarr.infrastructure.cache.control import clear_rendered_layout_cache
from streamarr.infrastructure.messaging.broker import worker_task
from streamarr.integrations.igdb.provider import IGDBUnavailable
from streamarr.modules.acquisition.services.acquisition import set_watch
from streamarr.modules.admin.schemas.activity_log import ActivityLogCreate
from streamarr.modules.admin.services.activity_log import ActivityLogService
from streamarr.modules.collections.services.list import ListService
from streamarr.modules.libraries.services.library import (
    LibraryService,
)
from streamarr.modules.media.models.media import (
    AvailabilityStatus,
    MediaItem,
    MediaType,
)
from streamarr.modules.media.routes.media_filters import (
    MediaListQuery,
    media_type_for_library,
)
from streamarr.modules.media.schemas.media import (
    AlbumWithTracks,
    ArtistTopTracks,
    MediaItemCreate,
    MediaItemDetail,
    MediaItemRead,
    MediaItemSummary,
    MediaItemUpdate,
    MediaSearchResponse,
    MovieCollection,
    PaginatedMediaSummaryResponse,
    SeasonWithEpisodes,
    ShowWithHierarchy,
)
from streamarr.modules.media.schemas.media_edit import (
    EditableMetadata,
    ManualMetadataUpdate,
    MediaExternalLinksResponse,
    MediaTrailer,
    MediaTrailersResponse,
    MediaTrailersUpdate,
    MetadataIdentifyApply,
    MetadataIdentifyResponse,
    MetadataIdentifyResult,
    MetadataLocale,
)
from streamarr.modules.media.services import catalog_queries, movie_collection
from streamarr.modules.media.services.catalog_queries import media_page
from streamarr.modules.media.services.media import MediaService
from streamarr.modules.media.services.media_access import (
    allowed_media_types_for_permissions,
    can_discover_media,
    catalog_limit,
    get_visible_media_item,
    lock_fields,
    require_library_access_for_media_type,
    require_media_mutation_access,
    require_media_play_access,
    require_media_read_access,
)
from streamarr.modules.media.services.media_serializer import (
    external_links_for_media as _external_links_for_media,
)
from streamarr.modules.media.services.media_serializer import (
    minimal_media_item_detail as _minimal_media_item_detail,
)
from streamarr.modules.media.services.metadata_editor import edit_fields, editor_data
from streamarr.modules.media.services.normalizers import (
    _parse_datetime,
    _provider_media_type,
    _trailer_candidates,
)
from streamarr.modules.media.services.summaries import media_summaries
from streamarr.modules.metadata.services.metadata import MetadataService
from streamarr.modules.metadata.services.translation import TranslationService
from streamarr.modules.music.services.popularity import top_tracks
from streamarr.modules.playback.services import availability as availability_service
from streamarr.modules.playback.services.media_streams import MediaStreamOptionsService
from streamarr.modules.recommendations.services.recommendation import (
    RecommendationService,
)
from streamarr.modules.transcoding.formats import display_quality, nominal_height
from streamarr.shared.extra_data import load_extra_data

logger = logging.getLogger(__name__)

router = APIRouter()


def _normalize_identify_result(raw: dict) -> dict | None:
    title = raw.get("title") or raw.get("name")
    provider_id = raw.get("provider_id") or raw.get("id") or raw.get("guid")
    if not isinstance(title, str) or not title.strip() or not provider_id:
        return None
    provider = (
        raw.get("provider") if isinstance(raw.get("provider"), str) else "metadata"
    )
    score = raw.get("score")
    if not isinstance(score, (int, float)):
        score = None
    return {
        "provider": provider.strip(),
        "provider_id": str(provider_id),
        "title": title.strip(),
        "original_title": raw.get("original_title")
        if isinstance(raw.get("original_title"), str)
        else None,
        "description": raw.get("description")
        if isinstance(raw.get("description"), str)
        else raw.get("overview")
        if isinstance(raw.get("overview"), str)
        else None,
        "tagline": raw.get("tagline") if isinstance(raw.get("tagline"), str) else None,
        "release_date": _parse_datetime(
            raw.get("release_date") or raw.get("first_air_date") or raw.get("date")
        ),
        "poster_path": raw.get("poster_path")
        if isinstance(raw.get("poster_path"), str)
        else raw.get("poster")
        if isinstance(raw.get("poster"), str)
        else None,
        "backdrop_path": raw.get("backdrop_path")
        if isinstance(raw.get("backdrop_path"), str)
        else raw.get("backdrop")
        if isinstance(raw.get("backdrop"), str)
        else None,
        "score": score,
        "platforms": [p for p in raw.get("platforms", []) if isinstance(p, str)]
        if isinstance(raw.get("platforms"), list)
        else [],
    }


def _identify_candidates(media_item: MediaItem) -> list[dict]:
    extra_data = load_extra_data(media_item)
    candidates: list[dict] = []
    for key in ("identify_results", "remote_metadata_results"):
        raw_candidates = extra_data.get(key)
        if isinstance(raw_candidates, list):
            candidates.extend(raw for raw in raw_candidates if isinstance(raw, dict))

    normalized = [_normalize_identify_result(raw) for raw in candidates]
    return [candidate for candidate in normalized if candidate is not None]


def _find_identify_candidate(
    media_item: MediaItem,
    *,
    provider: str,
    provider_id: str,
) -> dict | None:
    provider_key = provider.strip().lower()
    provider_id_key = provider_id.strip()
    for candidate in _identify_candidates(media_item):
        if (
            candidate["provider"].lower() == provider_key
            and candidate["provider_id"] == provider_id_key
        ):
            return candidate
    return None


@router.get("", response_model=PaginatedMediaSummaryResponse)
async def list_media_items(
    db: DatabaseSession,
    caller: CatalogCaller,
    filters: MediaListQuery = Depends(),
):
    """List media items with filtering and pagination."""
    current_user = caller.user
    permissions = await caller.permissions(db)
    if caller.client:
        if filters.is_favorite is not None or filters.is_played is not None:
            caller.client.require("activity")
        if filters.parent_guid:
            await caller.client.visible(filters.parent_guid)
    if not filters.media_type and filters.library_guid:
        library = await LibraryService(db).get_library(filters.library_guid)
        if library:
            filters.media_type = media_type_for_library(library.type)
            logger.info(
                "Inferred media_type %s from library %s",
                filters.media_type,
                library.name,
            )

    result = await media_page(
        db,
        current_user,
        permissions,
        filters.service_kwargs(),
        page=filters.page,
        per_page=filters.per_page,
        order_by=filters.order_by,
        order_desc=filters.order_desc,
    )
    if caller.client:
        return limited(
            result.model_dump(
                mode="json",
                include={
                    "page": True,
                    "per_page": True,
                    "total": True,
                    "total_pages": True,
                    "items": {
                        "__all__": {
                            "guid",
                            "media_type",
                            "title",
                            "release_date",
                            "availability_status",
                            "updated_at",
                        }
                    },
                },
            )
        )
    return result


class LocalMetadata(MediaItemSummary):
    """Display fields only. Never include filesystem paths or download links."""

    parent_guid: uuid.UUID | None
    sequence_number: int | None
    description: str | None
    tagline: str | None
    updated_at: datetime


class LocalMetadataPage(BaseModel):
    items: list[LocalMetadata]
    next_cursor: uuid.UUID | None


@router.get("/local/metadata/versions")
async def local_metadata_versions(
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
) -> list[str]:
    return await LibraryService(db).local_metadata_versions(
        allowed_media_types_for_permissions(current_user, permissions),
        catalog_limit(current_user, permissions),
        current_user.ui_language,
    )


@router.get("/local/metadata")
async def local_metadata(
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
    after: uuid.UUID | None = None,
    limit: int = Query(500, ge=1, le=500),
    bucket: int | None = Query(None, ge=0, le=15),
) -> LocalMetadataPage:
    """Page through visible file-backed titles and their parent containers."""
    items = await LibraryService(db).local_metadata_page(
        allowed_media_types_for_permissions(current_user, permissions),
        catalog_limit(current_user, permissions),
        bucket,
        after,
        limit + 1,
    )
    page = [LocalMetadata.model_validate(item) for item in items[:limit]]
    await TranslationService(db).apply_translations(page, current_user.ui_language)
    return LocalMetadataPage(
        items=page,
        next_cursor=page[-1].guid if len(items) > limit else None,
    )


@router.post("", response_model=MediaItemRead)
async def create_media_item(
    db: DatabaseSession,
    current_user: CurrentSuperuser,
    item: MediaItemCreate,
):
    """Create a new media item."""
    service = LibraryService(db)

    media_item = await service.create_media_item(
        title=item.title,
        media_type=item.media_type,
        parent_guid=item.parent_guid,
        sequence_number=item.sequence_number,
        original_title=item.original_title,
        description=item.description,
        tagline=item.tagline,
        release_date=item.release_date,
        poster_path=item.poster_path,
        backdrop_path=item.backdrop_path,
        availability_status=item.availability_status,
        extra_data=item.extra_data,
    )

    # Re-fetch with relationships to avoid lazy-loading in async context
    media_item = await service.get_media_item(
        media_item.guid,
        load_files=True,
        load_releases=True,
        load_external_ids=True,
    )

    await clear_rendered_layout_cache("media_changed")
    return MediaItemRead.model_validate(media_item)


@router.get("/{item_guid}", response_model=MediaItemDetail)
async def get_media_item(
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
    item_guid: uuid.UUID,
    load_files: bool = Query(True, description="Load associated files"),
    load_releases: bool = Query(True, description="Load available releases"),
    load_external_ids: bool = Query(True, description="Load external IDs"),
):
    """Get a specific media item by GUID."""
    return await catalog_queries.get_media_item(
        db,
        current_user,
        permissions,
        item_guid,
        load_files,
        load_releases,
        load_external_ids,
    )


async def _trailer_rows(db, item, candidates, user):
    from streamarr.modules.playback.services.trailer_play import choose

    preferred = await choose(db, item, user, candidates)
    return MediaTrailersResponse(
        items=[MediaTrailer(**row) for row in candidates],
        total=len(candidates),
        playback=preferred.state if preferred else None,
    )


@router.post("/{item_guid}/trailers/play")
async def play_trailer(
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
    item_guid: uuid.UUID,
    response: Response,
):
    """Choose from this title's metadata. A client cannot pass a source URL."""
    from streamarr.modules.playback.services.trailer_play import play

    item = await get_visible_media_item(db, item_guid, current_user, permissions)
    require_media_play_access(current_user, permissions, item)
    response.headers["Cache-Control"] = "private, no-store"
    return await play(db, item, current_user, response)


@router.get("/{item_guid}/trailers", response_model=MediaTrailersResponse)
async def get_media_trailers(
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
    item_guid: uuid.UUID,
):
    """Return metadata-backed trailers for a media item."""
    service = LibraryService(db)
    media_item = await service.get_media_item(item_guid)
    if not media_item:
        raise HTTPException(status_code=404, detail="Media item not found")

    require_media_read_access(
        current_user,
        permissions,
        media_item,
        hide_age_denials=True,
    )

    return await _trailer_rows(
        db,
        media_item,
        sorted(
            _trailer_candidates(media_item),
            key=lambda item: (
                item.get("published_at") or datetime.min.replace(tzinfo=UTC),
                item.get("official") is True,
            ),
            reverse=True,
        ),
        current_user,
    )


@router.put("/{item_guid}/trailers", response_model=MediaTrailersResponse)
async def update_media_trailers(
    db: DatabaseSession,
    current_user: CurrentSuperuser,
    item_guid: uuid.UUID,
    update: MediaTrailersUpdate,
):
    """Replace manually managed trailers for a media item."""
    service = LibraryService(db)
    media_item = await service.get_media_item(item_guid)
    if not media_item:
        raise HTTPException(status_code=404, detail="Media item not found")

    extra_data = dict(load_extra_data(media_item))
    extra_data["trailers"] = [
        item.model_dump(mode="json", exclude_none=True) for item in update.items
    ]
    media_item.extra_data = extra_data
    media_item.updated_at = datetime.now(UTC)
    await db.flush()
    await db.refresh(media_item)

    await ActivityLogService(db).create(
        ActivityLogCreate(
            event_type="metadata.trailers_update",
            message=f"Updated trailers for {media_item.title}",
            entity_type="media_item",
            entity_guid=media_item.guid,
            extra_data=json.dumps({"count": len(update.items)}, sort_keys=True),
        ),
        actor_guid=current_user.guid,
        commit=False,
    )
    await service.media.commit_metadata(media_item)

    await clear_rendered_layout_cache("media_changed")
    return await _trailer_rows(
        db, media_item, _trailer_candidates(media_item), current_user
    )


@router.patch("/{item_guid}", response_model=MediaItemRead)
async def update_media_item(
    db: DatabaseSession,
    current_user: CurrentSuperuser,
    item_guid: uuid.UUID,
    update: MediaItemUpdate,
):
    """Update a media item."""
    service = LibraryService(db)

    # Build update dict from non-None fields
    update_data = update.model_dump(exclude_unset=True)

    extra = update_data.get("extra_data")
    if "extra_data" in update_data:
        from streamarr.modules.gaming.services.installs.access import guard_profile

        await guard_profile(db, item_guid, extra)
    if isinstance(extra, dict) and isinstance(extra.get("coordinator"), dict):
        from streamarr.modules.gaming.services.container_profiles import (
            validate_settings,
        )

        env = extra["coordinator"].get("env")
        if isinstance(env, dict):
            try:
                validate_settings(env)
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc

    media_item = await service.update_media_item(item_guid, **update_data)

    if not media_item:
        raise HTTPException(status_code=404, detail="Media item not found")

    # Re-fetch with relationships to avoid lazy-loading in async context
    media_item = await service.get_media_item(
        media_item.guid,
        load_files=True,
        load_releases=True,
        load_external_ids=True,
    )

    await clear_rendered_layout_cache("media_changed")
    return MediaItemRead.model_validate(media_item)


@router.get("/{item_guid}/metadata/manual", response_model=EditableMetadata)
async def read_editable_metadata(
    db: DatabaseSession,
    current_user: CurrentSuperuser,
    item_guid: uuid.UUID,
    language: MetadataLocale | None = None,
):
    """Return original fields or just one translation, without source fallbacks."""
    item = await MediaService(db).get_by_id(item_guid)
    if not item:
        raise HTTPException(404, "Media item not found")
    try:
        return await editor_data(db, item, language)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.put("/{item_guid}/metadata/manual", response_model=MediaItemRead)
async def update_media_item_manual_metadata(
    db: DatabaseSession,
    current_user: CurrentSuperuser,
    item_guid: uuid.UUID,
    update: ManualMetadataUpdate,
):
    """Apply audited manual metadata edits to a media item."""
    service = LibraryService(db)
    media_item = await service.media.get_by_id(item_guid, for_update=True)
    if not media_item:
        raise HTTPException(status_code=404, detail="Media item not found")

    try:
        changed_fields = await edit_fields(db, media_item, update)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc

    media_item.last_metadata_updated_at = datetime.now(UTC)
    media_item.updated_at = datetime.now(UTC)
    await db.flush()
    await db.refresh(media_item)

    await ActivityLogService(db).create(
        ActivityLogCreate(
            event_type="metadata.manual_update",
            message=f"Manually updated metadata for {media_item.title}",
            entity_type="media_item",
            entity_guid=media_item.guid,
            extra_data=json.dumps(
                {
                    "changed_fields": sorted(set(changed_fields)),
                },
                sort_keys=True,
            ),
        ),
        actor_guid=current_user.guid,
        commit=False,
    )
    await service.media.commit_metadata(media_item)

    media_item = await service.get_media_item(
        media_item.guid,
        load_files=True,
        load_releases=True,
        load_external_ids=True,
    )
    await clear_rendered_layout_cache("media_changed")
    return MediaItemRead.model_validate(media_item)


@router.get("/{item_guid}/metadata/identify", response_model=MetadataIdentifyResponse)
async def search_media_identify_candidates(
    db: DatabaseSession,
    current_user: CurrentSuperuser,  # noqa: ARG001
    item_guid: uuid.UUID,
    provider: str | None = Query(None),
):
    """Return provider identification candidates stored for a media item."""
    service = LibraryService(db)
    media_item = await service.get_media_item(item_guid)
    if not media_item:
        raise HTTPException(status_code=404, detail="Media item not found")

    provider_filter = provider.strip().lower() if provider else None
    candidates = []
    for candidate in _identify_candidates(media_item):
        if provider_filter and candidate["provider"].lower() != provider_filter:
            continue
        candidates.append(candidate)

    candidates.sort(
        key=lambda item: item.get("score") if item.get("score") is not None else 0,
        reverse=True,
    )
    items = [MetadataIdentifyResult(**candidate) for candidate in candidates]
    return MetadataIdentifyResponse(items=items, total=len(items))


@router.get(
    "/{item_guid}/metadata/identify/live",
    response_model=MetadataIdentifyResponse,
)
async def search_live_media_identify_candidates(
    db: DatabaseSession,
    current_user: CurrentSuperuser,  # noqa: ARG001
    item_guid: uuid.UUID,
    provider: str,
    query: str | None = Query(None, min_length=1),
    limit: int = Query(10, ge=1, le=25),
):
    """Query a configured metadata provider for live identification candidates."""
    service = LibraryService(db)
    media_item = await service.get_media_item(item_guid)
    if not media_item:
        raise HTTPException(status_code=404, detail="Media item not found")

    try:
        candidates = await MetadataService(db).search_identify_candidates(
            domain=provider.strip().lower(),
            query=query or media_item.title,
            media_type=_provider_media_type(media_item),
            year=media_item.release_date.year if media_item.release_date else None,
            limit=limit,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except IGDBUnavailable as exc:
        raise HTTPException(503, "IGDB is unavailable or not configured") from exc

    normalized = [_normalize_identify_result(candidate) for candidate in candidates]
    items = [
        MetadataIdentifyResult(**candidate)
        for candidate in normalized
        if candidate is not None
    ]
    return MetadataIdentifyResponse(items=items, total=len(items))


def _apply_stored_candidate(media_item: MediaItem, body: MetadataIdentifyApply):
    candidate = _find_identify_candidate(
        media_item,
        provider=body.provider,
        provider_id=body.provider_id,
    )
    if not candidate:
        raise HTTPException(
            status_code=404, detail="Metadata identify result not found"
        )

    fields = (
        "title",
        "original_title",
        "description",
        "tagline",
        "release_date",
        "poster_path",
        "backdrop_path",
    )
    changed_fields: list[str] = []
    for field_name in fields:
        value = candidate.get(field_name)
        if value is not None and getattr(media_item, field_name) != value:
            setattr(media_item, field_name, value)
            changed_fields.append(field_name)

    extra_data = dict(load_extra_data(media_item))
    external_ids = extra_data.get("external_ids")
    if not isinstance(external_ids, dict):
        external_ids = {}
    external_ids[candidate["provider"]] = candidate["provider_id"]
    extra_data["external_ids"] = external_ids
    media_item.extra_data = extra_data
    changed_fields.append("external_ids")

    return candidate, changed_fields


async def _apply_igdb_candidate(db, media_item: MediaItem, provider_id: str):
    """Fetch the selected ID again. Never trust metadata supplied by the UI."""
    from streamarr.integrations.igdb import catalog
    from streamarr.modules.metadata.jobs.game_identification import (
        apply_links,
        configured_igdb,
    )

    if media_item.media_type != MediaType.GAMES or media_item.parent_guid:
        raise HTTPException(400, "IGDB requires a main game entry")
    if not (
        provider_id.isascii() and provider_id.isdecimal() and len(provider_id) <= 10
    ):
        raise HTTPException(422, "Invalid IGDB ID")
    igdb = await configured_igdb(db)
    if not igdb:
        raise HTTPException(503, "IGDB is not configured")
    number = int(provider_id)
    try:
        games = await catalog.game_details(igdb, [number])
    except IGDBUnavailable as exc:
        raise HTTPException(503, "IGDB is unavailable") from exc
    finally:
        await igdb.close()
    if number not in games:
        raise HTTPException(404, "IGDB game not found")
    fields = (
        "description",
        "release_date",
        "poster_path",
        "backdrop_path",
        "original_title",
        "min_age",
        "content_rating",
    )
    before = {field: getattr(media_item, field) for field in fields}
    if not await apply_links(db, {media_item.guid: games[number]}):
        raise HTTPException(409, "Game or IGDB ID is already linked or locked")
    changed = [key for key, old in before.items() if old != getattr(media_item, key)]
    return {"provider": "igdb", "provider_id": str(number)}, [*changed, "external_ids"]


@router.put("/{item_guid}/metadata/identify", response_model=MediaItemRead)
async def apply_media_identify_candidate(
    db: DatabaseSession,
    current_user: CurrentSuperuser,
    item_guid: uuid.UUID,
    body: MetadataIdentifyApply,
):
    """Apply a provider identification candidate to a media item."""
    service = LibraryService(db)
    media_item = await service.get_media_item(item_guid)
    if not media_item:
        raise HTTPException(status_code=404, detail="Media item not found")

    if body.provider.strip().lower() == "igdb":
        candidate, changed_fields = await _apply_igdb_candidate(
            db, media_item, body.provider_id.strip()
        )
    else:
        candidate, changed_fields = _apply_stored_candidate(media_item, body)

    media_item.last_metadata_updated_at = datetime.now(UTC)
    media_item.updated_at = datetime.now(UTC)
    await db.flush()
    await db.refresh(media_item)

    await ActivityLogService(db).create(
        ActivityLogCreate(
            event_type="metadata.identify_apply",
            message=f"Applied {candidate['provider']} metadata to {media_item.title}",
            entity_type="media_item",
            entity_guid=media_item.guid,
            extra_data=json.dumps(
                {
                    "provider": candidate["provider"],
                    "provider_id": candidate["provider_id"],
                    "changed_fields": sorted(set(changed_fields)),
                },
                sort_keys=True,
            ),
        ),
        actor_guid=current_user.guid,
        commit=False,
    )
    await service.media.commit_metadata(media_item)

    media_item = await service.get_media_item(
        media_item.guid,
        load_files=True,
        load_releases=True,
        load_external_ids=True,
    )
    await clear_rendered_layout_cache("media_changed")
    return MediaItemRead.model_validate(media_item)


@router.delete("/{item_guid}")
async def delete_media_item(
    db: DatabaseSession,
    current_user: CurrentUser,
    item_guid: uuid.UUID,
):
    """Delete a media item (cascades to files, releases, etc.)."""
    service = LibraryService(db)
    media_item = await service.get_media_item(item_guid)
    if not media_item:
        raise HTTPException(status_code=404, detail="Media item not found")

    require_media_mutation_access(current_user, media_item)

    await service.delete_media_item(item_guid)
    await clear_rendered_layout_cache("media_changed")
    return {"message": "Media item deleted successfully"}


# ==================== Search ====================


@router.get("/search/query", response_model=MediaSearchResponse)
async def search_media_items(
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
    # 1..200 chars — long enough for real titles, short enough to keep LIKE
    # patterns cheap even without an index.
    q: str = Query(..., min_length=1, max_length=200, description="Search query"),
    media_type: MediaType | None = Query(None, description="Filter by media type"),
    library_guid: uuid.UUID | None = Query(None, description="Filter by library"),
    limit: int = Query(50, ge=1, le=100, description="Max results"),
):
    """Search media items by title."""
    # Check library access for filtered media type
    if media_type:
        require_library_access_for_media_type(current_user, permissions, media_type)

    service = LibraryService(db)

    results = await service.search_media_items(
        query_string=q,
        library_guid=library_guid,
        media_type=media_type,
        limit=limit,
        slim=True,
        allowed_media_types=allowed_media_types_for_permissions(
            current_user, permissions
        ),
        max_age=catalog_limit(current_user, permissions),
    )

    results_read = await media_summaries(db, results, current_user.ui_language)
    return MediaSearchResponse(results=results_read, total=len(results_read))


# ==================== Hierarchical Operations ====================


def _catalog_child(item, user, permissions):
    result = MediaItemRead.model_validate(item)
    if locked := lock_fields(user, permissions, item):
        return result.model_copy(
            update={**locked, "extra_data": None, "files": [], "releases": []}
        )
    return result


@router.put("/{item_guid}/recommendation")
async def update_recommendation_preference(
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
    item_guid: uuid.UUID,
    hidden: bool,
):
    item = await get_visible_media_item(db, item_guid, current_user, permissions)
    await RecommendationService(db).set_excluded(current_user.guid, item, hidden)
    return {"hidden": hidden}


@router.get("/{item_guid}/recommendation")
async def recommendation_preference(
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
    item_guid: uuid.UUID,
):
    await get_visible_media_item(db, item_guid, current_user, permissions)
    hidden = await ListService(db).is_recommendation_hidden(
        current_user.guid, item_guid
    )
    return {"hidden": hidden}


@router.get("/{item_guid}/collection", response_model=MovieCollection)
async def get_movie_collection(
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
    item_guid: uuid.UUID,
):
    """Return all visible films in release order, including unimported parts."""
    item = await get_visible_media_item(db, item_guid, current_user, permissions)
    return await movie_collection.get_movie_collection(
        db, item, current_user, permissions
    )


@router.post("/{item_guid}/collection/{tmdb_id}/resolve")
async def resolve_movie_part(
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
    item_guid: uuid.UUID,
    tmdb_id: int,
) -> dict[str, uuid.UUID]:
    """Resolve one member of a visible film series to its local detail page."""
    item = await get_visible_media_item(db, item_guid, current_user, permissions)
    guid = await movie_collection.resolve_movie_part(
        db, item, current_user, permissions, tmdb_id
    )
    if not guid:
        raise HTTPException(status_code=404, detail="Movie not found in collection")
    return {"guid": guid}


@router.get("/{item_guid}/similar", response_model=list[MediaItemSummary])
async def get_media_item_similar(
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
    item_guid: uuid.UUID,
    limit: int = Query(20, ge=1, le=50),
):
    """Similar movies, shows or games with at least one source available to the viewer."""
    item = await get_visible_media_item(db, item_guid, current_user, permissions)
    svc = RecommendationService(db)
    try:
        return await svc.get_similar_items(item, current_user, permissions, limit)
    finally:
        await svc.close()


@router.get("/{item_guid}/children", response_model=list[MediaItemRead])
async def get_media_item_children(
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
    item_guid: uuid.UUID,
    order_by_sequence: bool = Query(
        True, description="Order by sequence number (season #, episode #, track #)"
    ),
    tracks_only: bool = Query(
        False, description="Flatten an artist's visible albums into tracks"
    ),
):
    """
    Get child media items.

    Examples:
    - Seasons of a show
    - Episodes of a season
    - Tracks of an album
    """
    service = LibraryService(db)

    parent = await service.get_media_item(item_guid)
    if not parent:
        raise HTTPException(status_code=404, detail="Media item not found")

    require_media_read_access(
        current_user,
        permissions,
        parent,
        metadata=True,
        hide_age_denials=True,
    )

    if tracks_only and parent.media_type in (MediaType.ARTISTS, MediaType.ALBUMS):
        queues = await service.get_music_tracks_bulk(
            [parent], current_user, permissions, order_by_sequence=order_by_sequence
        )
        children = queues.get(item_guid, [])
    else:
        children = [
            child
            for child in await service.get_children(
                parent_guid=item_guid, order_by_sequence=order_by_sequence
            )
            if can_discover_media(current_user, permissions, child)
        ]

    child_guids = [
        child.guid for child in children if child.media_type != MediaType.SONGS
    ]
    grandchild_counts = (
        await MediaService(db).get_child_counts(child_guids) if child_guids else {}
    )

    result = []
    for child in children:
        child_read = _catalog_child(child, current_user, permissions)
        child_read.children_count = grandchild_counts.get(child.guid, 0)
        result.append(child_read)

    ts = TranslationService(db)
    await ts.apply_translations(result, current_user.ui_language)

    return result


@router.get("/shows/{show_guid}/hierarchy", response_model=ShowWithHierarchy)
async def get_show_hierarchy(
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
    show_guid: uuid.UUID,
):
    """
    Get complete show hierarchy with all seasons and episodes.

    Returns structured data with show → seasons → episodes.
    """
    service = LibraryService(db)

    # Get show
    show = await service.get_media_item(
        show_guid, load_files=True, load_releases=True, load_external_ids=True
    )
    if not show or show.media_type not in [MediaType.SHOWS, "SHOWS"]:
        raise HTTPException(status_code=404, detail="Show not found")

    require_media_read_access(
        current_user,
        permissions,
        show,
        metadata=True,
        hide_age_denials=True,
    )

    seasons = [
        season
        for season in await service.get_children(show_guid, order_by_sequence=True)
        if can_discover_media(current_user, permissions, season)
    ]
    episodes_by_season = await service.get_children_bulk(
        [season.guid for season in seasons], order_by_sequence=True
    )

    hierarchy = ShowWithHierarchy(
        show=_catalog_child(show, current_user, permissions), seasons=[]
    )
    for season in seasons:
        episodes = [
            ep
            for ep in episodes_by_season.get(season.guid, [])
            if can_discover_media(current_user, permissions, ep)
        ]
        hierarchy.seasons.append(
            SeasonWithEpisodes(
                season=_catalog_child(season, current_user, permissions),
                episodes=[
                    _catalog_child(ep, current_user, permissions) for ep in episodes
                ],
            )
        )

    return hierarchy


@router.get("/artists/{artist_guid}/top-tracks", response_model=ArtistTopTracks)
async def get_artist_top_tracks(
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
    artist_guid: uuid.UUID,
    response: Response,
):
    """Public rankings mapped to permitted local songs, or this listener's own plays."""
    response.headers["Cache-Control"] = "private, no-store"
    library = LibraryService(db)
    artist = await library.get_media_item(artist_guid, load_external_ids=True)
    if not artist or artist.media_type != MediaType.ARTISTS:
        raise HTTPException(status_code=404, detail="Artist not found")
    require_media_read_access(
        current_user, permissions, artist, metadata=True, hide_age_denials=True
    )
    songs = await library.get_music_tracks_bulk(
        [artist], current_user, permissions, order_by_sequence=False, local_only=True
    )
    return await top_tracks(db, current_user.guid, artist, songs.get(artist_guid, []))


@router.get("/albums/{album_guid}/tracks", response_model=AlbumWithTracks)
async def get_album_tracks(
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
    album_guid: uuid.UUID,
):
    """Get album with all tracks."""
    service = LibraryService(db)

    # Get album
    album = await service.get_media_item(
        album_guid, load_files=True, load_releases=True, load_external_ids=True
    )
    if not album or album.media_type not in [MediaType.ALBUMS, "ALBUMS", "album"]:
        raise HTTPException(status_code=404, detail="Album not found")

    require_media_read_access(
        current_user,
        permissions,
        album,
        metadata=True,
        hide_age_denials=True,
    )

    # Get tracks
    tracks = [
        track
        for track in await service.get_children(album_guid, order_by_sequence=True)
        if can_discover_media(current_user, permissions, track)
    ]

    return AlbumWithTracks(
        album=_catalog_child(album, current_user, permissions),
        tracks=[_catalog_child(track, current_user, permissions) for track in tracks],
    )


# ==================== Releases ====================


@router.get("/{item_guid}/external-links", response_model=MediaExternalLinksResponse)
async def get_media_external_links(
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
    item_guid: uuid.UUID,
):
    """Return normalized provider URLs for a media item's stored external IDs."""
    service = LibraryService(db)
    media_item = await service.get_media_item(
        item_guid,
        load_files=False,
        load_releases=False,
        load_external_ids=True,
    )
    if not media_item:
        raise HTTPException(status_code=404, detail="Media item not found")

    require_media_read_access(
        current_user,
        permissions,
        media_item,
        hide_age_denials=True,
    )

    items = _external_links_for_media(media_item)
    return MediaExternalLinksResponse(items=items, total=len(items))


@router.get("/external/{provider}/{external_id}", response_model=MediaItemDetail | None)
async def get_by_external_id(
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
    provider: str,
    external_id: str,
    media_type: MediaType | None = Query(None, description="Filter by media type"),
):
    """Get media item by external ID (e.g., TMDB, IGDB)."""
    service = LibraryService(db)

    try:
        media_item = await service.get_by_external_id(
            provider=provider, external_id=external_id, media_type=media_type
        )
    except MultipleResultsFound as exc:
        raise HTTPException(
            status_code=409, detail="Ambiguous external ID. Specify media_type."
        ) from exc

    if not media_item:
        raise HTTPException(
            status_code=404, detail="Media item not found with that external ID"
        )

    require_media_read_access(
        current_user,
        permissions,
        media_item,
        hide_age_denials=True,
    )

    media_item = await service.get_media_item(
        media_item.guid,
        load_files=False,
        load_releases=False,
        load_external_ids=True,
    )
    return _minimal_media_item_detail(media_item)


# ==================== Availability Status ====================


@router.patch("/{item_guid}/availability")
async def update_availability_status(
    db: DatabaseSession,
    current_user: CurrentUser,
    item_guid: uuid.UUID,
    status: AvailabilityStatus,
):
    """Update the availability status of a media item."""
    service = LibraryService(db)

    media_item = await service.get_media_item(item_guid)
    if not media_item:
        raise HTTPException(status_code=404, detail="Media item not found")

    require_media_mutation_access(current_user, media_item)

    media_item = await service.update_availability_status(item_guid, status)

    return {"message": "Availability status updated", "status": status}


# ==================== Stream Information ====================


@router.get("/{item_guid}/streams")
async def get_media_streams(
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
    item_guid: uuid.UUID,
    media_source_id: uuid.UUID | None = None,
):
    """
    Get audio, subtitle, and quality options for a media item.

    Returns the available audio streams, subtitle streams, and quality options
    based on the media item's files and probe data.
    """
    service = LibraryService(db)
    media_item = await service.get_media_item(
        item_guid, load_files=True, load_releases=True
    )
    if not media_item:
        raise HTTPException(status_code=404, detail="Media item not found")

    require_media_read_access(
        current_user,
        permissions,
        media_item,
        hide_age_denials=True,
    )

    selected = None
    if media_source_id is not None:
        selected = next(
            (f for f in media_item.files if f.guid == media_source_id), None
        )
        if selected is None:
            raise HTTPException(status_code=404, detail="Media source not found")
    return MediaStreamOptionsService().build_options(media_item, selected)


@router.get("/{item_guid}/media-sources")
async def get_media_sources(
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
    item_guid: uuid.UUID,
):
    """Return concrete selectable media sources for a media item."""
    service = LibraryService(db)
    media_item = await service.get_media_item(item_guid, load_files=True)
    if not media_item:
        raise HTTPException(status_code=404, detail="Media item not found")

    require_media_read_access(
        current_user,
        permissions,
        media_item,
        hide_age_denials=True,
    )

    sources = []
    sorted_files = sorted(
        media_item.files or [],
        key=lambda file: (
            -nominal_height(file.height, file.width),
            -(file.height or 0),
            -(file.bitrate or 0),
            file.file_name or file.file_path,
        ),
    )
    for index, media_file in enumerate(sorted_files):
        sources.append(
            {
                "id": str(media_file.guid),
                "file_guid": str(media_file.guid),
                "name": media_file.file_name or media_file.file_path.rsplit("/", 1)[-1],
                "path": media_file.file_path,
                "container": media_file.format,
                "codec": media_file.codec,
                "quality": display_quality(
                    media_file.quality, media_file.height, media_file.width
                ),
                "width": media_file.width,
                "height": media_file.height,
                "bitrate": media_file.bitrate,
                "duration_seconds": media_file.duration,
                "file_size": media_file.file_size,
                "is_default": index == 0,
                "supports_direct_play": True,
                "supports_direct_stream": True,
                "download_url": f"/api/media/{media_item.guid}/files/{media_file.guid}/download",
                "stream_url": f"/api/stream/{media_item.guid}?file_guid={media_file.guid}",
            }
        )

    return {
        "item_guid": str(media_item.guid),
        "title": media_item.title,
        "media_type": media_item.media_type.value,
        "items": sources,
        "total": len(sources),
    }


@router.post("/{item_guid}/refresh-metadata")
async def refresh_media_metadata(
    db: DatabaseSession,
    current_user: CurrentUser,
    item_guid: uuid.UUID,
):
    """
    Trigger a metadata refresh for a media item.

    This queues a background task to fetch updated metadata from external providers
    (TMDB for movies/shows, IGDB for games, etc.).
    """
    service = LibraryService(db)

    # Verify item exists
    media_item = await service.get_media_item(
        item_guid, load_files=False, load_releases=False
    )
    if not media_item:
        raise HTTPException(status_code=404, detail="Media item not found")

    require_media_mutation_access(current_user, media_item)

    # Queue the refresh task
    await worker_task("refresh_media_item_metadata").kiq(str(item_guid))

    return {"message": "Metadata refresh queued", "item_guid": item_guid}


# ==================== Availability ====================


async def _availability(db, current_user, permissions, item_guid, game_platform):
    from streamarr.modules.gaming.services import launchers

    # Store cards and personal installations are virtual play targets. Use
    # the same grants and binding as launch, never run an indexer search.
    if launcher := launchers.identify(item_guid):
        item, _ = await launchers.resolve(
            db, current_user, permissions, launcher, item_guid
        )
        if game_platform not in (None, "pc"):
            raise HTTPException(422, "Unknown game platform")
        return availability_service.AvailabilityResult(
            status="available", target_guid=item.guid
        )

    media_item = await MediaService(db).get_media_item(item_guid)
    if not media_item:
        raise HTTPException(status_code=404, detail="Media item not found")
    require_media_read_access(
        current_user,
        permissions,
        media_item,
        hide_age_denials=True,
        metadata=True,
    )

    if game_platform is not None:
        from streamarr.modules.gaming.services.game_offerings import offered_platforms

        if (
            media_item.media_type != MediaType.GAMES
            or game_platform not in await offered_platforms(db, permissions)
        ):
            raise HTTPException(422, "Unknown game platform")
    return await availability_service.check_availability(
        db,
        media_item,
        current_user.guid,
        game_platform=game_platform,
        viewer=availability_service.Viewer(current_user, permissions),
    )


@router.get("/{item_guid}/availability")
async def get_media_availability(
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
    item_guid: uuid.UUID,
    game_platform: str | None = None,
):
    """Get availability status for a media item. Triggers auto-search if needed."""
    avail = await _availability(db, current_user, permissions, item_guid, game_platform)
    return {
        "status": avail.status,
        "target_guid": str(avail.target_guid) if avail.target_guid else None,
        "target_action": avail.target_action,
        "progress_seconds": avail.progress_seconds,
        "download_progress": avail.download_progress,
        "download_speed_bps": getattr(avail, "download_speed_bps", None),
        "download_status": avail.download_status,
        "download_phase": getattr(avail, "download_phase", None),
        "download_status_detail": getattr(avail, "download_status_detail", None),
        "is_watched": avail.is_watched,
        **({"access": avail.access} if getattr(avail, "access", None) else {}),
        **(
            {"installation": avail.installation}
            if getattr(avail, "installation", None)
            else {}
        ),
    }


@router.post("/{item_guid}/watch")
async def set_media_watch(
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
    item_guid: uuid.UUID,
    enabled: bool = Body(True, embed=True, strict=True),
):
    """Set a personal availability request. Replaying a request is idempotent."""
    item = await get_visible_media_item(db, item_guid, current_user, permissions)
    return await set_watch(db, current_user, item, enabled)


# ==================== Show Resume ====================
