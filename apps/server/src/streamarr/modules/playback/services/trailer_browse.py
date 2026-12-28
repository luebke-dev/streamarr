from pydantic import BaseModel
from sqlalchemy import ColumnElement
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.libraries.services.library import LibraryService
from streamarr.modules.media.models.media import MediaType
from streamarr.modules.media.schemas.media import MediaItemSummary
from streamarr.modules.media.schemas.media_edit import MediaTrailer
from streamarr.modules.media.services.media_access import catalog_limit
from streamarr.modules.media.services.media_visibility import allowed_media_types
from streamarr.modules.media.services.normalizers import _trailer_candidates
from streamarr.modules.users.models.user import User
from streamarr.modules.users.schemas.group import EffectivePermissions


class TrailerBrowseItem(BaseModel):
    """A visible library item with metadata-backed trailers."""

    media_item: MediaItemSummary
    trailers: list[MediaTrailer]
    trailer_count: int


class TrailerBrowseResponse(BaseModel):
    """Paginated trailer browse response."""

    items: list[TrailerBrowseItem]
    total: int
    skip: int
    limit: int


async def browse_trailers(
    db: AsyncSession,
    current_user: User,
    permissions: EffectivePermissions,
    media_type: MediaType | None = None,
    search_term: str | None = None,
    skip: int = 0,
    limit: int = 20,
    *,
    catalog_filter: ColumnElement[bool] | None = None,
):
    """Return visible media items that have metadata-backed trailers."""
    allowed = allowed_media_types(current_user, permissions, media_type)
    if not allowed:
        return TrailerBrowseResponse(items=[], total=0, skip=skip, limit=limit)

    items, counts = await LibraryService(db).trailer_page(
        allowed_media_types=allowed,
        max_age=catalog_limit(current_user, permissions),
        top_level_only=True,
        catalog_filter=catalog_filter,
        title_only=True,
        search_term=(search_term or "").strip() or None,
        limit=limit,
        offset=skip,
    )
    visible = []
    for media_item in items:
        trailers = [
            MediaTrailer(**candidate) for candidate in _trailer_candidates(media_item)
        ]
        visible.append(
            TrailerBrowseItem(
                media_item=MediaItemSummary.model_validate(media_item),
                trailers=trailers,
                trailer_count=len(trailers),
            )
        )
    return TrailerBrowseResponse(
        items=visible, total=sum(counts.values()), skip=skip, limit=limit
    )
