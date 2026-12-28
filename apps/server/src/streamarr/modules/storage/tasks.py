import logging

from streamarr.core.database import sessionmanager
from streamarr.infrastructure.messaging.broker import broker
from streamarr.modules.storage.jobs.cleanup import StorageCleanupWorker
from streamarr.modules.storage.services.storage_cleanup import StorageCleanupService

logger = logging.getLogger(__name__)


@broker.task(
    task_name="streamarr.worker:cleanup_orphaned_temp_files",
    schedule=[{"cron": "*/15 * * * *"}],
)  # Every 15 minutes
async def cleanup_orphaned_temp_files() -> dict:
    """
    Clean up orphaned temp files from old transcoding sessions.

    This task runs periodically to clean up temp files (.ts, .m3u8)
    that were not properly cleaned up when streams ended.

    Only unowned files older than two hours are eligible.
    """

    logger.info("Starting cleanup of orphaned temp files")

    try:
        async with sessionmanager.session() as db:
            cleanup_service = StorageCleanupService(db)
            result = await cleanup_service.cleanup_transcode_temp(max_age_hours=2)

            logger.info(
                "Orphaned temp cleanup complete: scanned %s, deleted %s",
                result["files_scanned"],
                result["files_deleted"],
            )

            return dict(result)

    except Exception as e:
        logger.error("Orphaned temp cleanup failed: %s", e, exc_info=True)
        raise


@broker.task(
    task_name="streamarr.worker:cleanup_storage", schedule=[{"cron": "0 */6 * * *"}]
)  # Every 6 hours
async def cleanup_storage() -> dict:
    """
    Run full storage cleanup to free disk space.

    This task runs periodically and:
    - Deletes old transcoding temp files (.ts, .m3u8)
    - Removes old completed/failed download records from DB
    - Cleans up orphaned media file records (file missing on disk)
    - Removes duplicate media files per media item

    Settings are loaded from the database (storage.* keys).
    """
    return await StorageCleanupWorker().cleanup_storage()


@broker.task(
    task_name="streamarr.worker:scheduled_database_backup",
    schedule=[{"cron": "0 2 * * *"}],
)  # Daily 02:00
async def scheduled_database_backup() -> dict:
    """Nightly pg_dump custom-format archive for disaster recovery.

    No-ops gracefully when pg_dump is not on PATH, so an image built without
    postgresql-client does not spam failures every night.
    """
    from streamarr.modules.link.services.link_backup import nightly
    from streamarr.modules.storage.jobs.backup import run_pg_dump_backup

    result = await run_pg_dump_backup("scheduled")
    if result.get("file"):
        await nightly(result["file"])
    return result


@broker.task(
    task_name="streamarr.worker:optimize_favorites", schedule=[{"cron": "* * * * *"}]
)
async def optimize_favorites() -> dict:
    """Advance the low-priority favorite storage job, including interrupted restores."""
    from streamarr.infrastructure.messaging.tick_lock import tick_lock
    from streamarr.modules.storage.services.favorite_optimization import tick

    async with tick_lock("favorite_optimization:tick", ttl=120, renew=True) as acquired:
        if not acquired:
            return {"skipped": "locked"}
        async with sessionmanager.session() as db:
            return await tick(db)
