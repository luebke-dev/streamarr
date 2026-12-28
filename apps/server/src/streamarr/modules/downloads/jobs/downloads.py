"""Download worker domain helpers."""

from __future__ import annotations

import asyncio
import logging

import httpx

from streamarr.core.database import sessionmanager
from streamarr.modules.downloads.services.download import DownloadService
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

            # Poll live progress only. The durable webhooks own import and retry.
            poll_downloaders = [
                downloader
                for downloader in downloaders
                if downloader.type.lower() in WEBHOOK_DOWNLOADERS.values()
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

    async def refresh_downloader(self, downloader_id: str) -> None:
        async with sessionmanager.session() as db:
            downloader = await self.downloader_service_cls(db).get_model_by_id(downloader_id)
            if downloader is None:
                logger.info("Downloader %s was removed; skipping refresh", downloader_id)
                return
            service = self.download_service_cls(db)
            client = service.get_downloader_client(downloader)
            try:
                async with asyncio.timeout(6):
                    updated = await service.update_downloads_from_client(downloader, client)
                logger.debug("Downloader %s updated %d transfers", downloader_id, updated)
                await service.recover_playback(downloader, client)
            except (httpx.HTTPError, TimeoutError, ValueError) as exc:
                logger.warning(
                    "Downloader %s unavailable (%s)", downloader_id, type(exc).__name__
                )
            finally:
                await client.close()
