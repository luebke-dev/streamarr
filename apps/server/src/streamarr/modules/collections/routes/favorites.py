import uuid

from fastapi import APIRouter, BackgroundTasks, Query, Response

from streamarr.api.clients import ActivityCaller, limited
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
    caller: ActivityCaller,
    type_prefix: str | None = None,
    available_only: bool = False,
    page: int = Query(1, ge=1),
    per_page: int | None = Query(None, ge=1, le=100),
) -> FavoriteListResponse | Response:
    """Return all favorites or an optionally paged, library-filtered selection."""
    user = caller.user
    condition = await catalog_condition(db, user) if available_only else None
    if caller.client:
        condition = caller.client.catalog_filter(condition)
        per_page = per_page or 25
    result = await FavoriteService(db, viewer=user).list_favorites(
        user.guid,
        type_prefix,
        ui_language=user.ui_language,
        limit=per_page,
        offset=(page - 1) * per_page if per_page else None,
        catalog_filter=condition,
    )
    if caller.client:
        return limited(
            result.model_dump(
                mode="json",
                include={
                    "total": True,
                    "items": {
                        "__all__": {
                            "media_item_guid",
                            "title",
                            "media_type",
                            "release_date",
                        }
                    },
                },
            )
        )
    return result
