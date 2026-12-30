import logging
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.libraries.services.catalog_availability import BrowseSources
from streamarr.modules.media.services.media_access import (
    catalog_limit,
    require_library_access,
    require_library_access_for_media_type,
)
from streamarr.modules.search.schemas.search import SearchRequest
from streamarr.modules.search.services import search
from streamarr.modules.search.services.local_search import LocalSearchService
from streamarr.modules.users.models.user import User
from streamarr.modules.users.schemas.group import EffectivePermissions

logger = logging.getLogger(__name__)


SEARCH_TYPE_TO_LIBRARY = {
    "movies": "movies",
    "shows": "series",
    "games": "games",
    "music": "music",
    "books": "books",
}


async def search_local_content(
    db: AsyncSession,
    search_request: SearchRequest,
    current_user: User,
    permissions: EffectivePermissions,
    *,
    sources: BrowseSources | None = None,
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
    # Layouts carry a ready-to-play inventory that must remain part of the SQL query.
    search_service = (
        search.SearchService(db)
        if sources is None and search_request.query
        else LocalSearchService(db, sources=sources)
    )
    try:
        return await browse_visible(
            search_service, search_request, current_user, permissions
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error("Local search error: %s", e)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Local search failed",
        )


async def browse_visible(
    service: search.SearchService | LocalSearchService,
    request: SearchRequest,
    user: User,
    permissions: EffectivePermissions,
    *,
    check_search_type: bool = True,
) -> dict[str, Any]:
    if check_search_type:
        require_library_access(
            user, permissions, SEARCH_TYPE_TO_LIBRARY.get(request.search_type.value)
        )
    if request.media_type:
        require_library_access_for_media_type(user, permissions, request.media_type)
    return await service.browse_local(
        request,
        user.guid,
        max_age=catalog_limit(user, permissions),
        allowed_libraries=permissions.allowed_libraries,
    )
