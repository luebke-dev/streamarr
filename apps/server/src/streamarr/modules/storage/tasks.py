import logging

from streamarr.core.database import sessionmanager
from streamarr.infrastructure.messaging.broker import broker
from streamarr.modules.media.services.media import MediaService
from streamarr.modules.storage.jobs.cleanup import StorageCleanupWorker

# Unified media models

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

    Files older than 2 hours are considered orphaned.
    """

    logger.info("Starting cleanup of orphaned temp files")

    try:
        async with sessionmanager.session() as db:
            cleanup_service = MediaService(db)
            result = await cleanup_service.cleanup_orphaned_temp_files(max_age_hours=2)

            logger.info(
                "Orphaned temp cleanup complete: scanned %s, deleted %s",
                result["files_scanned"],
                result["files_deleted"],
            )

            return result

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
