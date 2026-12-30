import math
import uuid

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.automation.jobs.descriptions import translation_status
from streamarr.modules.gaming.services import launchers
from streamarr.modules.gaming.services.game_editions import game_editions
from streamarr.modules.libraries.services.catalog_availability import bind_availability
from streamarr.modules.libraries.services.library import (
    MEDIA_ITEM_SLIM_LOAD_OPTIONS,
    LibraryService,
)
from streamarr.modules.libraries.services.library_filters import MediaFilters
from streamarr.modules.media.models.media import AvailabilityStatus, MediaType
from streamarr.modules.media.schemas.media import (
    MediaItemDetail,
    PaginatedMediaSummaryResponse,
)
from streamarr.modules.media.services.media_access import (
    allowed_media_types_for_permissions,
    can_mutate_media,
    catalog_limit,
    lock_fields,
    require_library_access_for_media_type,
    require_media_read_access,
)
from streamarr.modules.media.services.media_detail import MediaDetailService
from streamarr.modules.media.services.summaries import media_summaries
from streamarr.modules.users.models.user import User
from streamarr.modules.users.schemas.group import EffectivePermissions


async def media_page(
    db: AsyncSession,
    current_user: User,
    permissions: EffectivePermissions,
    filters: MediaFilters,
    *,
    page: int,
    per_page: int,
    order_by: str = "created_at",
    order_desc: bool = True,
) -> PaginatedMediaSummaryResponse:
    """Apply identical access, age and translation rules for HTTP and MCP."""
    service = LibraryService(db)
    media_type = filters.get("media_type")
    if media_type:
        for kind in media_type if isinstance(media_type, tuple) else (media_type,):
            require_library_access_for_media_type(current_user, permissions, kind)
    filter_kwargs: MediaFilters = {
        **filters,
        "user_guid": current_user.guid,
        "max_age": catalog_limit(current_user, permissions),
        "allowed_media_types": allowed_media_types_for_permissions(
            current_user, permissions
        ),
    }
    await bind_availability(db, filter_kwargs)
    items = await service.list_media_items(
        **filter_kwargs,
        limit=per_page,
        offset=(page - 1) * per_page,
        order_by=order_by,
        order_desc=order_desc,
        load_options=MEDIA_ITEM_SLIM_LOAD_OPTIONS,
    )
    total = await service.count_media_items(**filter_kwargs)
    total_pages = math.ceil(total / per_page) if total > 0 else 1
    items_read = await media_summaries(db, items, current_user.ui_language)
    # Each public listing filter already determines the status, including for
    # a series with playable episodes. Avoid another query or changing ORM rows.
    status = {
        "local": AvailabilityStatus.AVAILABLE,
        "releases": AvailabilityStatus.DOWNLOADABLE,
        "none": AvailabilityStatus.UNKNOWN,
    }.get(filters.get("availability") or "")
    if status is not None:
        for summary in items_read:
            summary.availability_status = status

    return PaginatedMediaSummaryResponse(
        items=items_read,
        total=total,
        page=page,
        per_page=per_page,
        total_pages=total_pages,
    )


async def get_media_item(
    db: AsyncSession,
    current_user: User,
    permissions: EffectivePermissions,
    item_guid: uuid.UUID,
    load_files: bool = True,
    load_releases: bool = True,
    load_external_ids: bool = True,
):
    """Get a specific media item by GUID."""
    if launcher := launchers.identify(item_guid):
        item, _ = await launchers.resolve(
            db, current_user, permissions, launcher, item_guid
        )
        return MediaItemDetail(
            guid=item.guid,
            title=item.title,
            media_type=item.media_type,
            extra_data={"launcher": launcher.key},
            availability_status=item.availability_status,
            created_at=item.created_at,
            updated_at=item.updated_at,
        )
    service = LibraryService(db)

    media_item = await service.get_media_item(
        item_guid,
        load_files=load_files,
        load_releases=load_releases,
        load_external_ids=load_external_ids,
    )

    if not media_item:
        raise HTTPException(status_code=404, detail="Media item not found")

    require_media_read_access(
        current_user,
        permissions,
        media_item,
        hide_age_denials=True,
        metadata=True,
    )

    denial = lock_fields(current_user, permissions, media_item)
    if denial:
        load_files = load_releases = False
    # Read before the localized text. A job that finishes between these reads
    # may delay the UI until the next event, but cannot expose a partial result as final.
    refresh_state = (
        await translation_status(db, item_guid)
        if can_mutate_media(current_user, media_item)
        else None
    )
    item_dict = await MediaDetailService(db).build_detail_payload(
        media_item,
        library_service=service,
        ui_language=current_user.ui_language,
        load_files=load_files,
        load_releases=load_releases,
        load_external_ids=load_external_ids,
    )
    if media_item.media_type == MediaType.GAMES:
        editions = await game_editions(db, catalog_limit(current_user, permissions))
        item_dict["game_editions"] = editions.choices(media_item.guid)
    if denial:
        item_dict.update(
            **denial,
            files=[],
            releases=[],
            extra_data=None,
        )
    return MediaItemDetail(**item_dict, metadata_translation_status=refresh_state)
