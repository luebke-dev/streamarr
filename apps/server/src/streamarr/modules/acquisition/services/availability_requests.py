"""Personal availability requests use the same release selection as playback."""

from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.acquisition.models.media_watch import MediaRequest
from streamarr.modules.acquisition.services.acquisition import (
    ACTIVE,
    WATCH_STATES,
    note,
)
from streamarr.modules.acquisition.services.auto_download import AutoDownloadService
from streamarr.modules.acquisition.services.review_alerts import (
    commit_updates,
    owner_can_read,
)
from streamarr.modules.media.models.media import MediaItem


async def relevant_requests(
    db: AsyncSession, item: MediaItem, *, released: bool, lock: bool = True
):
    """Match the exact leaf and any explicit watches on an empty parent collection."""
    selected = MediaRequest.media_item_guid == item.guid
    if item.parent_guid:
        parent = (
            select(MediaItem.parent_guid)
            .filter_by(guid=item.parent_guid)
            .scalar_subquery()
        )
        selected = or_(
            selected,
            MediaRequest.status.in_(WATCH_STATES)
            & MediaRequest.media_item_guid.in_([item.parent_guid, parent]),
        )
    query = select(MediaRequest).where(selected)
    if released:
        query = query.filter_by(status="watching")
    else:
        query = query.where(MediaRequest.status.in_(ACTIVE))
    if not lock:
        return list(await db.scalars(query.limit(1)))
    # Recheck after a concurrent import, second indexer or cancellation.
    return list(
        await db.scalars(
            query.order_by(MediaRequest.guid)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )


async def notify_matches(db: AsyncSession, item_id: UUID) -> int:
    """A title match in an RSS feed alone is never enough to notify a user."""
    item = await db.get(MediaItem, item_id)
    if not item or not (watches := await relevant_requests(db, item, released=True)):
        return 0
    service = AutoDownloadService(db)
    loaded = await service.load_media_item(str(item_id), refresh=True)
    if not loaded or not loaded.releases:
        return 0
    matched = []
    for case in watches:
        if not await owner_can_read(db, case.user_guid, loaded):
            continue
        best, _ = await service.rank_loaded(loaded, user_guid=str(case.user_guid))
        if best is not None:
            case.status = "matched"
            note(case, None, "")
            matched.append(case)
    if matched:
        await commit_updates(db, matched, loaded.title)
    return len(matched)


async def reconcile_imports(db: AsyncSession) -> None:
    """Pick up local scans or imports that completed without an item callback."""
    from streamarr.modules.acquisition.services.acquisition import complete
    from streamarr.modules.media.models.media import MediaFile
    from streamarr.modules.playback.services.source_selection import (
        available_local_items,
    )

    # Start with open requests. Do not stat the entire library each minute.
    pending = select(MediaRequest.media_item_guid).where(
        MediaRequest.status.in_(ACTIVE)
    )
    rows = await db.scalars(
        select(MediaFile.media_item_guid)
        .where(MediaFile.media_item_guid.in_(pending))
        .distinct()
    )
    for item_id in await available_local_items(db, rows):
        await complete(db, item_id)
