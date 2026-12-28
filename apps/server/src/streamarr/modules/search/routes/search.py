"""Unified search API endpoint covering all content types.

The search works as follows:
1. Results are primarily fetched from the metadata provider (TMDB).
2. If the provider is unreachable, fall back to the local database.
3. Discovered media items are automatically queued for metadata import.
"""

import asyncio
import logging
from collections.abc import AsyncIterator, Callable, Coroutine
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from streamarr.api.dependencies import (
    CurrentSuperuser,
    CurrentUser,
    DatabaseSession,
    UserPermissionsDep,
)
from streamarr.modules.media.services.media_access import (
    catalog_limit,
    require_library_access,
)
from streamarr.modules.search.schemas.search import (
    SearchRequest,
    SearchResponse,
    SearchType,
)
from streamarr.modules.search.services import local_queries, search
from streamarr.modules.search.services.local_queries import SEARCH_TYPE_TO_LIBRARY
from streamarr.modules.search.services.local_search import music_subtype

router = APIRouter()

logger = logging.getLogger(__name__)


NDJSON = "application/x-ndjson"


async def _search_session(db: DatabaseSession) -> AsyncIterator[search.SearchService]:
    service = search.SearchService(db)
    try:
        yield service
    finally:
        await service.close()


async def _stream_search(
    run: Callable[[search.Preview | None], Coroutine[Any, Any, dict[str, Any]]],
) -> AsyncIterator[str]:
    """An optional early page, then the authoritative response on the same connection."""
    ready = asyncio.get_running_loop().create_future()
    task = asyncio.create_task(run(ready.set_result))
    try:
        await asyncio.wait((ready, task), return_when=asyncio.FIRST_COMPLETED)
        if not task.done():
            page = SearchResponse[dict[str, Any]].model_validate(ready.result())
            yield '{"preview":' + page.model_dump_json(exclude_none=True) + "}\n"
        final = SearchResponse[dict[str, Any]].model_validate(await task)
        yield '{"result":' + final.model_dump_json(exclude_none=True) + "}\n"
    except Exception:
        # Headers may already have been sent. A truncated preview is never a full result.
        logger.exception("Streaming search failed")
        yield '{"error":"search_failed"}\n'
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


@router.post(
    "/", response_model=SearchResponse, responses={200: {"content": {NDJSON: {}}}}
)
async def search_all_content(
    search_request: SearchRequest,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
    background_tasks: BackgroundTasks,
    search_service: Annotated[search.SearchService, Depends(_search_session)],
    accept: Annotated[str, Header()] = "",
) -> dict[str, Any] | StreamingResponse:
    """Search active catalogs or browse the local library. Interactive clients can opt into a preview."""
    query = (search_request.query or "").strip()
    category = (search_request.media_type or "").upper()
    if search_request.search_type == SearchType.ALL and (
        category == "MUSIC" or music_subtype(category)
    ):
        search_request = search_request.model_copy(
            update={"search_type": SearchType.MUSIC}
        )

    # Provider data has no trustworthy age rating. Finish every permission check
    # before opening a stream and never send a provider preview for gated accounts.
    local = (
        not query
        or catalog_limit(current_user, permissions) is not None
        or search_request.has_library_filters
    )
    if not local:
        require_library_access(
            current_user,
            permissions,
            SEARCH_TYPE_TO_LIBRARY.get(search_request.search_type.value),
        )

    async def resolve(on_preview: search.Preview | None) -> dict[str, Any]:
        if local:
            result = await local_queries.browse_visible(
                search_service,
                search_request,
                current_user,
                permissions,
                check_search_type=bool(query),
            )
        else:
            result = await search_service.search(
                search_request,
                queue_import=True,
                allowed_libraries=permissions.allowed_libraries,
                background_tasks=background_tasks,
                on_preview=on_preview,
            )
            if result.get("hits"):
                result["hits"] = await search_service.enrich_with_library_status(
                    result["hits"]
                )

        if (
            query
            and search_request.page == 1
            and not search_request.has_library_filters
        ):
            list_hits = await search_service.search_lists(query, current_user.guid)
            if list_hits:
                result["list_hits"] = list_hits
        return result

    if (
        not local
        and search_request.page == 1
        and accept.split(",", 1)[0].strip() == NDJSON
    ):
        return StreamingResponse(
            _stream_search(resolve),
            media_type=NDJSON,
            headers={
                "Cache-Control": "private, no-store",
                "X-Accel-Buffering": "no",
                "Vary": "Accept",
            },
        )

    try:
        return await resolve(None)
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("Search error: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Search failed"
        ) from exc


@router.post("/local", response_model=SearchResponse)
async def search_local_content(
    db: DatabaseSession,
    search_request: SearchRequest,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
) -> dict[str, Any]:
    """Search the local database only.

    Useful when callers explicitly want to limit results to already-imported
    media items.

    Args:
        search_request: The search request with all parameters.
        current_user: The current user.

    Returns:
        SearchResponse: Search results from the local database.
    """
    return await local_queries.search_local_content(
        db, search_request, current_user, permissions
    )


class GetOrImportRequest(BaseModel):
    """Request body for synchronous get-or-import endpoint."""

    tmdb_id: int | None = None
    igdb_id: int | None = None
    musicbrainz_id: UUID | None = None
    album_mbid: UUID | None = None
    release_mbid: UUID | None = None
    openlibrary_id: str | None = Field(None, pattern=r"^OL[0-9]{1,16}W$")
    media_type: str


class GetOrImportResponse(BaseModel):
    """Response from the get-or-import endpoint."""

    guid: str
    library_guid: str | None = None


@router.post("/get-or-import", response_model=GetOrImportResponse)
async def get_or_import_media_item(
    db: DatabaseSession,
    request: GetOrImportRequest,
    current_user: CurrentSuperuser,  # noqa: ARG001 - Required for admin auth
) -> GetOrImportResponse:
    """Check whether a media item already exists in the local DB and, if not,
    synchronously import it from the provider before returning.

    Args:
        db: Database session.
        request: Provider id and media type.
        current_user: The current user.

    Returns:
        GetOrImportResponse: guid and library_guid of the imported/existing item.

    Raises:
        HTTPException 400: When media_type is invalid or no id is supplied.
        HTTPException 404: When the import failed.
    """
    if request.media_type.upper() not in (
        "MOVIES",
        "SHOWS",
        "GAMES",
        "MUSIC",
        "ARTISTS",
        "ALBUMS",
        "SONGS",
        "BOOKS",
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid media_type '{request.media_type}'. "
            "Allowed: MOVIES, SHOWS, GAMES, MUSIC, ARTISTS, ALBUMS, SONGS, BOOKS",
        )

    if request.media_type.upper() == "BOOKS" and not request.openlibrary_id:
        raise HTTPException(status_code=400, detail="Expected an Open Library work ID")

    if request.media_type.upper() == "GAMES" and not request.igdb_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="igdb_id is required for media_type GAMES",
        )

    music_ids = {}
    if request.media_type.upper() in ("MUSIC", "ARTISTS", "ALBUMS", "SONGS"):
        if not request.musicbrainz_id:
            raise HTTPException(
                status_code=400, detail="musicbrainz_id is required for music"
            )
        music_ids["musicbrainz_id"] = str(request.musicbrainz_id)
        if request.media_type.upper() == "SONGS":
            if not request.album_mbid or not request.release_mbid:
                raise HTTPException(
                    status_code=400,
                    detail="A recording requires its release group and release",
                )
            music_ids.update(
                album_mbid=str(request.album_mbid),
                release_mbid=str(request.release_mbid),
            )
    elif request.musicbrainz_id:
        raise HTTPException(status_code=400, detail="Expected a music media type")

    if request.media_type.upper() in ("MOVIES", "SHOWS") and not request.tmdb_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="tmdb_id is required for media_type MOVIES/SHOWS",
        )

    search_service = search.SearchService(db)
    try:
        result = await search_service.get_or_import_item(
            tmdb_id=request.tmdb_id,
            igdb_id=request.igdb_id,
            openlibrary_id=request.openlibrary_id,
            media_type_str=request.media_type.upper(),
            **music_ids,
        )
        if not result:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Could not import item. "
                "There may be no active library for this media type.",
            )
        return GetOrImportResponse(
            guid=result["guid"],
            library_guid=result.get("library_guid"),
        )
    finally:
        await search_service.close()
