"""Download worker domain helpers."""

from __future__ import annotations

import asyncio
import logging
from contextlib import AsyncExitStack

import httpx

from streamarr.core.database import sessionmanager
from streamarr.modules.downloads.services.download import DownloadService
from streamarr.modules.downloads.services.download_status import note_retry
from streamarr.modules.downloads.services.downloader import (
    WEBHOOK_DOWNLOADERS,
    DownloaderService,
)

logger = logging.getLogger(__name__)


class DownloadRefreshWorker:
    def __init__(
        self,
        downloader_service_cls=DownloaderService,
        download_service_cls=DownloadService,
    ) -> None:
        self.downloader_service_cls = downloader_service_cls
        self.download_service_cls = download_service_cls

    async def refresh_downloads(self, refresh_downloader_task) -> None:
        logger.info("Starting refresh of downloads from all downloaders")
        try:
            async with sessionmanager.session() as db:
                downloaders = await self.downloader_service_cls(db).get_all()

            # Usenet polls only non-terminal states. Its webhook owns imports and retries.
            poll_downloaders = [
                downloader
                for downloader in downloaders
                if downloader.type.lower() == WEBHOOK_DOWNLOADERS["usenet"]
                or downloader.type.lower() not in WEBHOOK_DOWNLOADERS.values()
            ]

            from streamarr.modules.downloads.services.download_control import (
                DownloadControlService,
            )

            for iteration in range(6):
                if downloaders:
                    try:
                        async with sessionmanager.session() as db:
                            await DownloadControlService(db).protect_storage()
                    except Exception:
                        logger.exception("Storage check failed during queue refresh")
                logger.info(
                    "Refreshing downloads (iteration %d/6)...",
                    iteration + 1,
                )
                for downloader in poll_downloaders:
                    await refresh_downloader_task.kiq(str(downloader.guid))

                if iteration < 5:
                    await asyncio.sleep(10)
        except Exception as exc:
            logger.error("Download refresh failed: %s", exc)
            raise

    async def refresh_downloader(
        self,
        downloader_id: str,
        *,
        handle_completed_download_task,
        auto_download_media_item_task,
    ) -> None:
        async with sessionmanager.session() as db:
            # Worker clients need the internal model, including credentials.
            # The public read schema deliberately omits those secrets.
            downloader = await self.downloader_service_cls(db).get_model_by_id(downloader_id)
            if downloader is None:
                logger.info("Downloader %s was removed; skipping refresh", downloader_id)
                return
            download_service = self.download_service_cls(db)

            async with AsyncExitStack() as stack:
                client = download_service.get_downloader_client(downloader)
                stack.push_async_callback(client.close)
                try:
                    report = await download_service.update_downloads_from_client(downloader, client)
                except (httpx.ConnectError, httpx.ConnectTimeout, httpx.ReadTimeout) as exc:
                    logger.warning("Downloader %s unreachable: %s", downloader.label, exc)
                    return

                logger.info(
                    "Refreshed downloader %s: %s updated, %s completed, %s failed",
                    downloader_id, report.updated, len(report.completed), len(report.failed),
                )
                for download, path in report.completed:
                    if not path:
                        path = await self._completed_download_path(client, download)
                        if path and not await download_service.claim_resolved_path(download, path):
                            continue
                    if path:
                        await handle_completed_download_task.kiq(
                            download.external_id, path, None, str(download.guid)
                        )
                    else:
                        logger.warning("Completed download %s has no path", download.external_id)
                for download in report.failed:
                    await self._handle_failed_download(
                        download_service, client, download, auto_download_media_item_task
                    )

    async def _completed_download_path(self, client, download) -> str | None:
        try:
            job_detail = await client.get_job(download.external_id)
            path = job_detail.get("path") or job_detail.get("output_path")
            if path and hasattr(client, "_map_path"):
                path = client._map_path(path)
            return path
        except Exception as exc:
            logger.warning("Cannot resolve path for %s: %s", download.external_id, exc)
            return None

    async def _handle_failed_download(self, service, client, download, retry_task) -> None:
        media_guid = await service.retry_after_failure(download)
        if media_guid:
            await retry_task.kiq(
                str(media_guid), None, str(download.user_guid) if download.user_guid else None
            )
            await note_retry(download.guid, "search")
        try:
            await client.remove_old(download.external_id)
        except Exception as exc:
            logger.warning("Failed to remove failed download from client history: %s", exc)
