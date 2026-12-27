"""Trailer browsing endpoints."""

from fastapi import APIRouter, Query

from streamarr.api.dependencies import CurrentUser, DatabaseSession, UserPermissionsDep
from streamarr.modules.libraries.services.catalog_availability import catalog_condition
from streamarr.modules.media.models.media import MediaType
from streamarr.modules.playback.services import trailer_browse
from streamarr.modules.playback.services.trailer_browse import (
    TrailerBrowseResponse,
)

router = APIRouter()


@router.get("", response_model=TrailerBrowseResponse)
async def browse_trailers(
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
    media_type: MediaType | None = Query(None, description="Filter by media type"),
    search_term: str | None = Query(None, max_length=200),
    skip: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
    available_only: bool = False,
):
    """Return visible media items that have metadata-backed trailers."""
    return await trailer_browse.browse_trailers(
        db, current_user, permissions, media_type, search_term, skip, limit,
        catalog_filter=await catalog_condition(db, current_user, permissions) if available_only else None,
    )
