import logging
from typing import Any
from uuid import UUID

from sqlalchemy import func, select

from streamarr.core.database import sessionmanager
from streamarr.infrastructure.messaging.broker import broker
from streamarr.modules.acquisition.jobs.rss_sync import rss_sync_impl
from streamarr.modules.acquisition.jobs.upgrade_scan import tick_upgrade_scan_impl
from streamarr.modules.downloads.clients.base import NORMAL

# Unified media models
from streamarr.modules.media.models.media import (
    MediaFile,
    MediaItem,
)

logger = logging.getLogger(__name__)


@broker.task(task_name="streamarr.worker:search_media_item_releases")
async def search_media_item_releases(
    media_item_guid: str,
    user_guid: str | None = None,
    force: bool = False,
    search_ticket: str | None = None,
) -> None:
    """Search for releases for a specific media item and store them (without downloading).

    This is used to automatically find releases when a user views a media item,
    including games without a local file or configured launcher.

    Uses Sonarr/Radarr-style matching to filter releases that actually match
    the media item's title.

    Args:
        media_item_guid: GUID of the media item to search releases for
        user_guid: Optional GUID of the user who triggered the search
    """
    from streamarr.modules.acquisition.services.release_search import (
        ReleaseSearchService,
    )

    try:
        async with sessionmanager.session() as db:
            service = ReleaseSearchService(db)
            await service.search_and_store_releases(
                media_item_guid, user_guid, force=force
            )
    except Exception as e:
        logger.error(
            "Failed to search releases for media item %s: %s", media_item_guid, e
        )
        raise
    finally:
        if search_ticket:
            from streamarr.modules.acquisition.services import search_dispatch

            await search_dispatch.finished(media_item_guid, search_ticket)


async def _backfill_pending(db, media_item_guid: str, user_guid: str | None) -> bool:
    """Recheck the live monitor and its owner, including favorites of ancestors."""
    from streamarr.infrastructure.observability.monitoring import (
        MonitoringService,
        favorite_autodownload_enabled,
    )
    from streamarr.modules.collections.services.favorite_scope import (
        favorite_ids,
        lineage,
    )

    guid = UUID(media_item_guid)
    item = await db.scalar(
        MonitoringService(db).missing_query().where(MediaItem.guid == guid)
    )
    if item is None:
        return False
    if item.monitored_source != "favorite":
        return user_guid is None
    if not await favorite_autodownload_enabled(db):
        return False
    tree = lineage({guid})
    owners = favorite_ids(UUID(user_guid) if user_guid else None)
    return bool(
        await db.scalar(select(tree.c.node).where(tree.c.node.in_(owners)).limit(1))
    )


@broker.task(task_name="streamarr.worker:auto_download_media_item")
async def auto_download_media_item(
    media_item_guid: str,
    user_preferences: dict[str, Any] | None = None,
    user_guid: str | None = None,
    backfill: bool = False,
    upgrade: bool = False,
    replace_media_file_guid: str | None = None,
    platform: str | None = None,
    priority: int = NORMAL,
) -> None:
    """
    Automatically download the best available release for a media item.

    This task:
    1. Gets all available releases for the media item
    2. Scores them using the library plugin's quality scoring
    3. Selects the best one
    4. Starts the download

    Args:
        media_item_guid: GUID of the media item
        user_preferences: Optional user quality preferences
        user_guid: Optional GUID of the requesting user (used for language scoring)
    """
    from streamarr.modules.acquisition.services.auto_download import AutoDownloadService

    try:
        if backfill:
            # Independent broker messages can run concurrently. Wait for the
            # search to commit, then select in a fresh session so a cached
            # relationship cannot hide the new releases.
            async with sessionmanager.session() as db:
                if not await _backfill_pending(db, media_item_guid, user_guid):
                    return
            await search_media_item_releases(media_item_guid, user_guid, force=True)
        async with sessionmanager.session() as db:
            if backfill and not await _backfill_pending(db, media_item_guid, user_guid):
                return
            service = AutoDownloadService(db)
            await service.auto_download(
                media_item_guid,
                user_preferences,
                user_guid,
                upgrade=upgrade,
                replace_media_file_guid=replace_media_file_guid,
                backfill=backfill,
                search_missing=not backfill,
                platform=platform,
                priority=priority,
            )
    except Exception as e:
        logger.error("Failed to auto-download media item %s: %s", media_item_guid, e)
        raise


@broker.task(
    task_name="streamarr.worker:rss_sync", schedule=[{"cron": "*/5 * * * *"}]
)  # Every 5 minutes
async def rss_sync() -> dict:
    """Poll RSS-enabled indexers and accelerate monitored acquisition."""
    return await rss_sync_impl()


@broker.task(task_name="streamarr.worker:process_rss_release")
async def process_rss_release(item_id: str, favorite_id: str | None = None) -> None:
    from streamarr.modules.acquisition.services.rss_sync import process_announcement

    async with sessionmanager.session() as db:
        await process_announcement(
            db, UUID(item_id), UUID(favorite_id) if favorite_id else None
        )


@broker.task(
    task_name="streamarr.worker:tick_upgrade_scan", schedule=[{"cron": "*/15 * * * *"}]
)  # Every 15 minutes
async def tick_upgrade_scan() -> dict:
    """Scan monitored leaves and enqueue profile-gated upgrades."""
    return await tick_upgrade_scan_impl()


@broker.task(
    task_name="streamarr.worker:run_upgrade_search", retry_on_error=True, delay=30
)
async def run_upgrade_search(media_item_guid: str) -> dict:
    """Force-search one monitored item and attempt an upgrade grab."""
    from streamarr.modules.acquisition.services.upgrade_scan import (
        run_upgrade_search_impl,
    )

    return await run_upgrade_search_impl(media_item_guid)


@broker.task(
    task_name="streamarr.worker:dispatch_media_requests",
    schedule=[{"cron": "* * * * *"}],
)
async def dispatch_media_requests():
    from streamarr.modules.acquisition.services.acquisition import (
        reconcile_imports,
        retry_approved,
    )

    async with sessionmanager.session() as db:
        await reconcile_imports(db)
        return await retry_approved(db)


@broker.task(task_name="streamarr.worker:process_issue")
async def process_issue(issue_id: str) -> None:

    from streamarr.modules.acquisition.services.issue_actions import run

    async with sessionmanager.session() as db:
        await run(db, UUID(issue_id))


@broker.task(
    task_name="streamarr.worker:reconcile_issues",
    schedule=[{"cron": "* * * * *"}],
)
async def reconcile_issues() -> None:
    from streamarr.modules.acquisition.services.issue_actions import reconcile

    async with sessionmanager.session() as db:
        await reconcile(db)


@broker.task(task_name="streamarr.worker:acquire_request")
async def acquire_request(case_id: str, dispatch_id: str | None = None) -> None:

    from streamarr.modules.acquisition.models.media_watch import MediaRequest
    from streamarr.modules.acquisition.services.acquisition import complete
    from streamarr.modules.acquisition.services.auto_download import AutoDownloadService
    from streamarr.modules.acquisition.services.review_alerts import commit_updates

    async with sessionmanager.session() as db:
        case = await db.get(MediaRequest, UUID(case_id), with_for_update=True)
        if not case or case.status != "queued":
            return
        # A failed commit after publish must not replay an older approval.
        if case.dispatch_id != (UUID(dispatch_id) if dispatch_id else None):
            return
        if dispatch_id:
            # Consume this generation atomically with the first worker write.
            case.dispatch_id = None
            await db.flush()
        item = await db.get(MediaItem, case.media_item_guid)
        if item is None:
            case.status = "cancelled"
            case.note(None, "Media item no longer exists")
            await db.commit()
            return
        try:
            result = await AutoDownloadService(db).auto_download(
                str(item.guid),
                user_guid=str(case.user_guid),
            )
        except Exception:
            logger.exception("Could not start approved request %s", case_id)
            await db.rollback()
            await db.refresh(case)
            await db.refresh(item)
            result = None
        if result:
            await db.commit()
        else:
            await complete(db, item.guid)
            await db.refresh(case)
            if case.status == "queued":
                case.status = "waiting"
                case.note(None, "No matching release or downloader")
                await commit_updates(db, [case], item.title, needs_review=True)


@broker.task(
    task_name="streamarr.worker:reconcile_manual_media",
    schedule=[{"cron": "17 */6 * * *"}],
)
async def reconcile_manual_media():
    from streamarr.infrastructure.observability.monitoring import refresh_manual

    async with sessionmanager.session() as db:
        return await refresh_manual(db)


@broker.task(
    task_name="streamarr.worker:deferred_media", schedule=[{"cron": "*/5 * * * *"}]
)
async def deferred_media():
    has_file = (
        select(MediaFile.guid)
        .where(MediaFile.media_item_guid == MediaItem.guid)
        .exists()
    )
    async with sessionmanager.session() as db:
        items = await db.execute(
            select(MediaItem, has_file)
            .where(MediaItem.deferred_until <= func.now())
            .order_by(MediaItem.deferred_until, MediaItem.guid)
            .limit(25)
            .with_for_update(skip_locked=True)
        )
        for item, on_disk in items:
            if item.monitored:
                if on_disk:
                    await run_upgrade_search.kiq(str(item.guid))
                else:
                    await auto_download_media_item.kiq(
                        str(item.guid), None, None, backfill=True
                    )
            item.deferred_until = None
        await db.commit()
