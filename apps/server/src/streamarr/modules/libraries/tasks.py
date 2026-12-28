import uuid

from streamarr.core.database import sessionmanager
from streamarr.infrastructure.messaging.broker import broker
from streamarr.modules.libraries.jobs.library_scan import scan_libraries_impl
from streamarr.modules.libraries.services.library import LibraryService
from streamarr.modules.libraries.services.library_post_scan import dispatch_post_scan
from streamarr.modules.libraries.services.library_scanner import LibraryScanBusy


@broker.task(task_name="streamarr.worker:scan_media_libraries")
async def scan_media_libraries() -> dict:
    """Explicitly reconcile all enabled media directories."""
    result = await scan_libraries_impl(force=True)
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
    return await scan_libraries_impl(force=False)


@broker.task(
    task_name="streamarr.worker:scan_changed_library", retry_on_error=True, delay=15
)
async def scan_changed_library(library_guid: str) -> dict:
    """Reconcile one watcher-affected library with a distributed lock."""
    library_id = uuid.UUID(library_guid)
    async with sessionmanager.session() as db:
        service = LibraryService(db)
        library = await service.get_library(library_id)
        if not library or not library.enabled:
            return {"status": "skipped"}
        try:
            _files, result = await service.scan_library_with_result(library.guid)
        except LibraryScanBusy:
            return {"status": "already_running"}
        await db.commit()
        await dispatch_post_scan(library, result)
        return {
            "status": "completed",
            "added": result.added,
            "updated": result.updated,
            "removed": result.removed,
        }
