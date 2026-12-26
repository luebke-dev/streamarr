import uuid

from fastapi import APIRouter, BackgroundTasks

from streamarr.api.dependencies import CurrentUser, DatabaseSession
from streamarr.infrastructure.cache.control import clear_rendered_layout_cache
from streamarr.modules.collections.schemas.favorite import (
    FavoriteListResponse,
    FavoriteStatusResponse,
)
from streamarr.modules.collections.services.favorite import FavoriteService
from streamarr.modules.libraries.services.catalog_availability import catalog_condition

router = APIRouter()


@router.get("/{type_prefix}/{item_guid}/status", response_model=FavoriteStatusResponse)
async def get_favorite_status(
    type_prefix: str,
    item_guid: uuid.UUID,
    db: DatabaseSession,
    current_user: CurrentUser,
) -> FavoriteStatusResponse:
    """Check whether the current user has favorited a given media item."""
    return await FavoriteService(db, viewer=current_user).get_status(type_prefix, item_guid, current_user.guid)


@router.post("/{type_prefix}/{item_guid}", response_model=FavoriteStatusResponse)
async def toggle_favorite(
    type_prefix: str,
    item_guid: uuid.UUID,
    background_tasks: BackgroundTasks,
    db: DatabaseSession,
    current_user: CurrentUser,
) -> FavoriteStatusResponse:
    """Toggle the favorite status for a media item. Returns the new status."""
    result = await FavoriteService(db, viewer=current_user).toggle(type_prefix, item_guid, current_user.guid)
    background_tasks.add_task(clear_rendered_layout_cache, "favorites_changed")
    return result


# Register at both "" and "/" so the route matches /api/favorites and
# /api/favorites/. Without this, FastAPI's redirect_slashes turns the
# slash form into a 307 that some browser/axios combos don't follow,
# and a stale frontend bundle pinned to the slash form silently sees
# no favorites. include_in_schema=False on the alias to keep OpenAPI clean.
@router.get("", response_model=FavoriteListResponse)
@router.get("/", response_model=FavoriteListResponse, include_in_schema=False)
async def list_favorites(
    db: DatabaseSession,
    current_user: CurrentUser,
    type_prefix: str | None = None,
    available_only: bool = False,
) -> FavoriteListResponse:
    """Return all favorites for the current user, optionally filtered by media type."""
    return await FavoriteService(db, viewer=current_user).list_favorites(
        current_user.guid, type_prefix, ui_language=current_user.ui_language,
        catalog_filter=await catalog_condition(db, current_user) if available_only else None,
    )
