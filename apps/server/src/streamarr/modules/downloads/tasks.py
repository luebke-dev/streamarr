import logging
import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from streamarr.core.database import sessionmanager
from streamarr.infrastructure.messaging.broker import broker
from streamarr.modules.downloads.jobs.downloads import DownloadRefreshWorker
from streamarr.modules.downloads.models.downloads import Download
from streamarr.modules.downloads.queries import SUPPORTED_DOWNLOAD
from streamarr.modules.downloads.services.download import DownloadService
from streamarr.modules.downloads.services.download_status import note_retry
from streamarr.modules.downloads.services.downloader import DownloaderService
from streamarr.modules.downloads.services.import_delivery import resume_imports
from streamarr.modules.libraries.types import get_plugin_instance

# Unified media models
from streamarr.modules.media.models.media import (
    MediaFile,
    MediaItem,
    MediaReleaseLink,
)

logger = logging.getLogger(__name__)


@broker.task(
    task_name="streamarr.worker:refresh_downloads", schedule=[{"cron": "* * * * *"}]
)
async def refresh_downloads() -> None:
    """Refresh downloads from all configured downloaders every 10 seconds.

    Taskiq cron only supports per-minute granularity, so this task
    loops internally and kicks off refresh_downloader tasks every
    10 seconds for the duration of one minute.

    """
    try:
        async with sessionmanager.session() as db:
            await resume_imports(db, handle_completed_download)
    except Exception:
        logger.exception("Could not resume delayed imports")
    await DownloadRefreshWorker(DownloaderService, DownloadService).refresh_downloads(
        refresh_downloader
    )


async def _add_download_impl(
    release_guid: str, media_type: str, user_guid: str | None = None
) -> None:
    """Shared implementation for adding downloads of any media type."""
    async with sessionmanager.session() as db:
        download_service = DownloadService(db)
        downloaders = await DownloaderService(db).get_models()

        uid = uuid.UUID(user_guid) if user_guid else None
        download = await download_service.add_media_download(
            release_guid, downloaders, media_type, uid
        )
        if download:
            logger.info(
                "Successfully added %s download: %s", media_type, download.title
            )

            # Publish WebSocket event so the UI updates in real-time
            try:
                from streamarr.infrastructure.messaging.redis_event import (
                    get_redis_event_service,
                )

                # Resolve media_item_guid from release link chain
                result = await db.execute(
                    select(MediaReleaseLink)
                    .where(MediaReleaseLink.guid == uuid.UUID(str(release_guid)))
                    .options(selectinload(MediaReleaseLink.release))
                )
                link = result.scalar_one_or_none()
                if link and link.release:
                    redis_service = get_redis_event_service()
                    await redis_service.publish_media_item_updated(
                        media_item_id=link.release.media_item_guid,
                        update_type="download_updated",
                        data={
                            "download_title": download.title,
                            "download_status": download.status,
                        },
                    )
            except Exception as e:
                logger.debug("Failed to publish download_updated event: %s", e)
        else:
            logger.error(
                "Failed to add %s download for release %s", media_type, release_guid
            )


@broker.task(task_name="streamarr.worker:add_download")
async def add_download(release_guid: str, user_guid: str | None = None) -> None:
    """Add a movie download."""
    await _add_download_impl(release_guid, "movie", user_guid)


@broker.task(task_name="streamarr.worker:add_show_download")
async def add_show_download(release_guid: str, user_guid: str | None = None) -> None:
    """Add an episode download."""
    await _add_download_impl(release_guid, "show", user_guid)


@broker.task(task_name="streamarr.worker:add_music_download")
async def add_music_download(release_guid: str, user_guid: str | None = None) -> None:
    """Add a music download."""
    await _add_download_impl(release_guid, "music", user_guid)


async def _maybe_trigger_intro_detection(db, result: dict) -> None:
    """Auto-trigger intro detection after a TV episode is imported."""
    from streamarr.modules.playback.tasks import detect_intro_outro_season

    try:
        media_item_guid = result.get("media_item_guid")
        if not media_item_guid:
            return

        item_result = await db.execute(
            select(MediaItem).where(MediaItem.guid == uuid.UUID(media_item_guid))
        )
        media_item = item_result.scalar_one_or_none()
        if not media_item or not media_item.parent_guid:
            return

        # Check this is an episode (has season parent which has show parent)
        season_result = await db.execute(
            select(MediaItem).where(MediaItem.guid == media_item.parent_guid)
        )
        season = season_result.scalar_one_or_none()
        if not season or not season.parent_guid:
            return

        # Fingerprint is now extracted during episode import in shows.py.
        # Just check if enough episodes have fingerprints to trigger detection.

        # Count episodes with fingerprints in this season
        ep_count = await db.scalar(
            select(func.count(func.distinct(MediaItem.guid)))
            .join(MediaFile, MediaFile.media_item_guid == MediaItem.guid)
            .where(
                MediaItem.parent_guid == season.guid,
                MediaFile.chromaprint_raw.isnot(None),
            )
        )

        if (ep_count or 0) >= 2:
            logger.info(
                "Auto-triggering intro detection for season %s (%d episodes with fingerprints)",
                season.guid,
                ep_count,
            )
            await detect_intro_outro_season.kiq(str(season.guid))
    except Exception as e:
        logger.warning("Failed to auto-trigger intro detection: %s", e)


async def _maybe_trigger_credits_detection(result: dict) -> None:
    """Auto-trigger credits detection after a movie is imported."""
    from streamarr.modules.playback.tasks import detect_credits_movie

    try:
        media_item_guid = result.get("media_item_guid")
        # Only trigger for movies (result has movie_title, not season_number)
        if not media_item_guid or "movie_title" not in result:
            return

        logger.info(
            "Auto-triggering credits detection for movie %s",
            result.get("movie_title", media_item_guid),
        )
        await detect_credits_movie.kiq(media_item_guid)
    except Exception as e:
        logger.warning("Failed to auto-trigger credits detection: %s", e)


@broker.task(task_name="streamarr.worker:promote_favorite_to_library")
async def promote_favorite_to_library(media_item_guid: str) -> None:
    """Copy an rclone-registered media_file into /library after favoriting."""
    from streamarr.modules.libraries.types import (
        get_library_type_for_media_item_type,
    )
    from streamarr.modules.media.models.media import MediaFile, MediaItem

    try:
        async with sessionmanager.session() as db:
            from sqlalchemy import select

            item = await db.get(MediaItem, media_item_guid)
            if not item:
                return

            library_type = get_library_type_for_media_item_type(item.media_type)
            plugin = get_plugin_instance(item.media_type) or (
                get_plugin_instance(library_type) if library_type else None
            )
            if not plugin or not hasattr(plugin, "promote_to_library"):
                return

            files_result = await db.execute(
                select(MediaFile).where(MediaFile.media_item_guid == item.guid)
            )
            for mf in files_result.scalars().all():
                try:
                    await plugin.promote_to_library(mf, db)
                except Exception as e:
                    logger.warning(
                        "promote_to_library failed for %s: %s",
                        mf.file_path,
                        e,
                    )
    except Exception as e:
        logger.error(
            "promote_favorite_to_library failed for %s: %s", media_item_guid, e
        )


@broker.task(
    task_name="streamarr.worker:handle_completed_download",
    retry_on_error=True,
    delay=30,
)
async def handle_completed_download(
    external_id: str,
    path: str,
    expected_files: list[str] | None = None,
    download_guid: str | None = None,
) -> None:
    """Handle a completed download by its external ID."""
    from streamarr.modules.acquisition.tasks import auto_download_media_item

    try:
        async with sessionmanager.session() as db:
            download_service = DownloadService(db)
            result = await download_service.handle_completed_download(
                external_id,
                path,
                expected_files=expected_files,
                download_guid=download_guid,
            )

            if result.get("deferred"):
                logger.info(
                    "Deferring import of %s until storage is ready", external_id
                )
                return
            if result["success"]:
                logger.info(
                    "Handled completed download %s: %s files imported",
                    external_id,
                    result.get("files_imported", 0),
                )

                # Auto-trigger intro detection for TV show episodes
                await _maybe_trigger_intro_detection(db, result)

                # Auto-trigger credits detection for movies
                await _maybe_trigger_credits_detection(result)
            else:
                logger.error(
                    "Failed to handle completed download %s: %s",
                    external_id,
                    result.get("error"),
                )

                # If the release was blacklisted, automatically try the next best release
                retry_info = await download_service.handle_failed_download(
                    result, external_id, download_guid=download_guid
                )
                if retry_info:
                    await auto_download_media_item.kiq(
                        retry_info["media_item_guid"], None, retry_info["user_guid"]
                    )
                    await note_retry(download_guid, "search")

    except Exception as e:
        logger.error("Failed to handle completed download %s: %s", external_id, e)
        raise


@broker.task(task_name="streamarr.worker:refresh_downloader")
async def refresh_downloader(downloader_id: str) -> None:
    """Refresh a specific downloader by its ID."""
    from streamarr.modules.acquisition.tasks import auto_download_media_item

    await DownloadRefreshWorker(DownloaderService, DownloadService).refresh_downloader(
        downloader_id,
        handle_completed_download_task=handle_completed_download,
        auto_download_media_item_task=auto_download_media_item,
    )


_STUCK_DOWNLOAD_MIN_AGE_MINUTES = 10


_STUCK_DOWNLOAD_MAX_AGE_HOURS = 6


@broker.task(
    task_name="streamarr.worker:retry_stuck_downloads",
    schedule=[{"cron": "*/15 * * * *"}],
)  # Every 15 minutes
async def retry_stuck_downloads() -> dict:
    """
    Re-dispatch downloads that were never handed to a downloader.

    A download is created as `pending` and only gets its `external_id` once a
    downloader accepts it. When that hand-off failed — a timeout, a dead
    indexer host — the row stayed pending with no job behind it and nothing
    ever looked at it again: it sat in the queue forever, looking like it was
    still working.
    """
    from datetime import timedelta

    from sqlalchemy import select

    from streamarr.modules.acquisition.services.auto_download import dispatch_download
    from streamarr.modules.downloads.models.downloads import DownloadStatus

    now = datetime.now(UTC)
    result = {"stuck": 0, "retried": 0, "failed": 0}

    async with sessionmanager.session() as db:
        rows = await db.execute(
            select(Download)
            .where(Download.status == DownloadStatus.PENDING)
            .where(SUPPORTED_DOWNLOAD)
            .where(
                Download.dispatch_started_at.is_(None)
                | Download.external_id.is_not(None)
            )
            .where(
                Download.created_at
                < now - timedelta(minutes=_STUCK_DOWNLOAD_MIN_AGE_MINUTES)
            )
        )
        stuck = rows.scalars().all()
        result["stuck"] = len(stuck)

        for download in stuck:
            created = download.created_at
            if created is None:  # excluded by the age predicate
                continue
            # SQLite drops offsets when loading timestamps. Stored values are UTC.
            age = now - (created if created.tzinfo else created.replace(tzinfo=UTC))
            link_guid = download.media_release_link_guid

            if age > timedelta(hours=_STUCK_DOWNLOAD_MAX_AGE_HOURS) or not link_guid:
                await DownloadService(db).mark_as_failed(
                    download,
                    download.error_reason
                    or "No downloader accepted this release (gave up retrying)",
                )
                result["failed"] += 1
                logger.warning(
                    "Giving up on stuck download %s (%s), pending for %s",
                    download.guid,
                    download.title,
                    age,
                )
                continue

            try:
                await dispatch_download(
                    download.type or "",
                    link_guid,
                    str(download.user_guid) if download.user_guid else None,
                )
            except Exception:
                # The row remains pending for the next sweep. Do not lose other retries.
                logger.exception("Could not enqueue pending download %s", download.guid)
                result["enqueue_errors"] = result.get("enqueue_errors", 0) + 1
                continue
            result["retried"] += 1
            logger.info(
                "Retrying stuck download %s (%s)", download.guid, download.title
            )

        await db.commit()

    logger.info(
        "Stuck download check: %s stuck, %s retried, %s failed",
        result["stuck"],
        result["retried"],
        result["failed"],
    )
    return result
