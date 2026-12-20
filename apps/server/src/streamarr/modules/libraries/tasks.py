import logging
import uuid

from streamarr.core.database import sessionmanager
from streamarr.infrastructure.messaging.broker import broker
from streamarr.modules.libraries.jobs.library_scan import scan_all_libraries_impl
from streamarr.modules.libraries.services.library import LibraryService
from streamarr.modules.search.jobs import search_index as search_index_worker

# Unified media models

logger = logging.getLogger(__name__)


@broker.task(task_name="streamarr.worker:scan_media_libraries")
async def scan_media_libraries() -> dict:
    """Explicitly reconcile all enabled media directories."""
    from streamarr.modules.media.tasks import probe_media_file
    from streamarr.modules.metadata.tasks import (
        download_missing_subtitles,
        identify_scanned_media,
        refresh_media_item_metadata,
    )

    result = await scan_all_libraries_impl(
        probe_media_file.kiq,
        enqueue_identify=identify_scanned_media.kiq,
        enqueue_metadata=refresh_media_item_metadata.kiq,
        enqueue_subtitles=download_missing_subtitles.kiq,
        enqueue_search_index=search_index_worker.reindex_media_item.kiq,
    )
    # The task log reports a normal return as success. A manual scan must
    # distinguish an empty catalog from a skipped or partially failed scan.
    if result["status"] == "already_running":
        raise RuntimeError("library_scan_already_running")
    if result["failed"]:
        raise RuntimeError("One or more library scans failed. Check the activity log.")
    return result


@broker.task(
    task_name="streamarr.worker:tick_media_library_scans",
    schedule=[{"cron": "*/15 * * * *"}],
)
async def tick_media_library_scans() -> dict:
    """Run due library scans using the configured interval."""
    from streamarr.modules.libraries.jobs.library_scan import scan_libraries_impl
    from streamarr.modules.media.tasks import probe_media_file
    from streamarr.modules.metadata.tasks import (
        download_missing_subtitles,
        identify_scanned_media,
        refresh_media_item_metadata,
    )

    return await scan_libraries_impl(
        force=False,
        enqueue_probe=probe_media_file.kiq,
        enqueue_identify=identify_scanned_media.kiq,
        enqueue_metadata=refresh_media_item_metadata.kiq,
        enqueue_subtitles=download_missing_subtitles.kiq,
        enqueue_search_index=search_index_worker.reindex_media_item.kiq,
    )


@broker.task(
    task_name="streamarr.worker:scan_changed_library", retry_on_error=True, delay=15
)
async def scan_changed_library(library_guid: str) -> dict:
    """Reconcile one watcher-affected library with a distributed lock."""
    from streamarr.infrastructure.messaging.tick_lock import tick_lock
    from streamarr.modules.libraries.services.library_post_scan import (
        PostScanEnqueuers,
        dispatch_post_scan,
    )
    from streamarr.modules.media.tasks import probe_media_file
    from streamarr.modules.metadata.tasks import (
        download_missing_subtitles,
        identify_scanned_media,
        refresh_media_item_metadata,
    )

    library_id = uuid.UUID(library_guid)
    lock_key = f"library_scan:library:{library_id}:lock"
    async with tick_lock(lock_key, ttl=3600, raise_on_error=True) as acquired:
        if not acquired:
            return {"status": "already_running"}
        async with sessionmanager.session() as db:
            service = LibraryService(db)
            library = await service.get_library(library_id)
            if not library or not library.enabled:
                return {"status": "skipped"}
            _files, result = await service.scan_library_with_result(library.guid)
            await db.commit()
            await dispatch_post_scan(
                library,
                result,
                PostScanEnqueuers(
                    probe=probe_media_file.kiq,
                    identify=identify_scanned_media.kiq,
                    metadata=refresh_media_item_metadata.kiq,
                    subtitles=download_missing_subtitles.kiq,
                    search_index=search_index_worker.reindex_media_item.kiq,
                ),
            )
            return {
                "status": "completed",
                "added": result.added,
                "updated": result.updated,
                "removed": result.removed,
            }
