import logging
from typing import Any

from streamarr.modules.downloads.clients.base import HttpDownloader

logger = logging.getLogger(__name__)


class Spotdl(HttpDownloader):
    """Spotify track downloader plugin using the spotdl HTTP API.

    Downloads Spotify tracks as OGG files (320 kbps) via librespot.
    The ``url`` parameter passed to :meth:`add_by_url` is expected to be a
    Spotify track ID (e.g. ``3n3Ppam7vgaVa1iaRUc9Lp``).
    """

    mount = "spotdl"
    statuses = {**HttpDownloader.statuses, "done": "Completed"}

    def get_name(self) -> str:
        return "spotdl"

    # ------------------------------------------------------------------
    # HttpDownloader interface
    # ------------------------------------------------------------------

    async def add_by_url(self, url: str, **kwargs) -> dict[str, Any]:
        """Queue a Spotify track for download.

        Args:
            url: Spotify track ID, URI, or URL.
        """
        track_id = url.split(":")[-1].split("/")[-1]
        data = await self._request("POST", "/api/jobs", json={"track_id": track_id})
        return {
            "job_id": data.get("id"),
            "track_id": data.get("track_id"),
            "status": data.get("status"),
        }

    def _download(self, job: dict[str, Any]) -> dict[str, Any]:
        row = super()._download(job)
        path = job.get("path") or job.get("output_path")
        row["path"] = self._map_path(path) if path else path
        row["progress"] = 100 if job.get("status") in ("completed", "done") else 0
        return row

    async def remove(self, download_id: str | list[str]) -> Any:
        """Remove is not supported by spotdl — no-op."""
        logger.debug("spotdl does not support removing jobs")
        return None

    async def pause_download(self, download_id: str) -> Any:
        """Pause is not supported by spotdl — no-op."""
        logger.debug("spotdl does not support pausing downloads")
        return None

    async def resume_job(self, download_id: str) -> Any:
        """Resume is not supported by spotdl — no-op."""
        logger.debug("spotdl does not support resuming downloads")
        return None

    async def pause_queue(self) -> Any:
        """Pause queue is not supported by spotdl — no-op."""
        logger.debug("spotdl does not support pausing the queue")
        return None

    async def resume_queue(self) -> Any:
        """Resume queue is not supported by spotdl — no-op."""
        logger.debug("spotdl does not support resuming the queue")
        return None


PLUGIN_CLASS = Spotdl
