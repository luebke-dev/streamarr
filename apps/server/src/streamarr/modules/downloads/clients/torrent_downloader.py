import logging
from typing import Any

from streamarr.modules.downloads.clients.base import HttpDownloader

logger = logging.getLogger(__name__)


class TorrentDownloader(HttpDownloader):
    """BitTorrent downloader plugin using the torrent-downloader HTTP API.

    The ``url`` parameter passed to :meth:`add_by_url` is expected to be a
    magnet URI (e.g. ``magnet:?xt=urn:btih:...``) or a torrent file URL.
    """

    mount = "torrent"
    statuses = {
        **HttpDownloader.statuses,
        "seeding": "Seeding",
        "cancelled": "Cancelled",
    }

    def get_name(self) -> str:
        return "torrent_downloader"

    # ------------------------------------------------------------------
    # HttpDownloader interface
    # ------------------------------------------------------------------

    async def add_by_url(self, url: str, **kwargs) -> dict[str, Any]:
        """Queue a torrent for download.

        Args:
            url: Magnet URI or HTTP URL to a .torrent file.
        """
        if url.startswith("magnet:"):
            payload = {"magnet_uri": url}
        else:
            payload = {"torrent_url": url}

        if "name" in kwargs:
            payload["name"] = kwargs["name"]
        if "category" in kwargs:
            payload["category"] = kwargs["category"]
        if "priority" in kwargs:
            payload["priority"] = kwargs["priority"]

        data = await self._request("POST", "/api/jobs", json=payload)
        return {
            "job_id": data.get("id"),
            "info_hash": data.get("info_hash"),
            "status": data.get("status"),
        }

    def _download(self, job: dict[str, Any]) -> dict[str, Any]:
        row = super()._download(job)
        path = job.get("destination")
        row["path"] = self._map_path(path) if path else path
        for key in (
            "download_speed",
            "upload_speed",
            "peers_connected",
            "seeds_connected",
        ):
            row[key] = job.get(key, 0)
        row["speed_bps"] = row["download_speed"]
        return row

    async def pause_download(self, download_id: str) -> Any:
        """Pause is not supported — no-op."""
        logger.debug("torrent-downloader does not support pausing downloads")
        return None

    async def resume_job(self, download_id: str) -> Any:
        """Resume is not supported — no-op."""
        logger.debug("torrent-downloader does not support resuming downloads")
        return None

    async def pause_queue(self) -> Any:
        """Pause queue is not supported — no-op."""
        logger.debug("torrent-downloader does not support pausing the queue")
        return None

    async def resume_queue(self) -> Any:
        """Resume queue is not supported — no-op."""
        logger.debug("torrent-downloader does not support resuming the queue")
        return None


PLUGIN_CLASS = TorrentDownloader
