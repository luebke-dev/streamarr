from typing import Any

from streamarr.modules.downloads.clients.base import HttpDownloader


class UsenetDownloader(HttpDownloader):
    """Usenet downloader plugin using the usenet-downloader HTTP API.

    The ``url`` parameter passed to :meth:`add_by_url` is expected to be a
    URL to an NZB file (e.g. ``https://indexer.example/get/abc123``).
    """

    mount = "usenet"
    statuses = {**HttpDownloader.statuses, "paused": "Paused", "cancelled": "Cancelled"}

    def get_name(self) -> str:
        return "usenet_downloader"

    # ------------------------------------------------------------------
    # HttpDownloader interface
    # ------------------------------------------------------------------

    async def add_by_url(self, url: str, **kwargs) -> dict[str, Any]:
        """Queue an NZB for download.

        Args:
            url: URL to an NZB file.
        """
        payload: dict[str, Any] = {"nzb_url": url}

        # name is required by the usenet-downloader API
        if "name" in kwargs:
            payload["name"] = kwargs["name"]
        else:
            payload["name"] = url.split("/")[-1].split("?")[0] or "download"
        if "category" in kwargs:
            payload["category"] = kwargs["category"]
        if "priority" in kwargs:
            payload["priority"] = kwargs["priority"]

        data = await self._request("POST", "/api/jobs", json=payload)
        return {
            "job_id": data.get("id"),
            "name": data.get("name"),
            "status": data.get("status"),
        }

    def _download(self, job: dict[str, Any]) -> dict[str, Any]:
        row = super()._download(job)
        # Empty destinations resolve to the local download root for Usenet only.
        row["path"] = self._map_path(job.get("destination") or "")
        row["speed_bps"] = job.get("speed_bps", 0)
        return row

    async def pause_download(self, download_id: str) -> Any:
        return await self._request("POST", f"/api/jobs/{download_id}/pause")

    async def resume_job(self, download_id: str) -> Any:
        return await self._request("POST", f"/api/jobs/{download_id}/resume")

    async def pause_queue(self) -> Any:
        return await self._request("POST", "/api/control/pause")

    async def resume_queue(self) -> Any:
        return await self._request("POST", "/api/control/resume")

    async def get_control(self) -> dict[str, Any] | None:
        data = await self._request("GET", "/api/control")
        if not isinstance(data, dict):
            return None
        return {
            "paused": bool(data.get("paused")),
            "speed_limit_kbps": data.get("speed_limit_kbps") or None,
        }

    async def set_speedlimit(self, limit_kbps: int | None) -> Any:
        # 0 is the downloader's "no limit" marker.
        payload = {"kbps": int(limit_kbps or 0)}
        return await self._request("POST", "/api/control/speedlimit", json=payload)


PLUGIN_CLASS = UsenetDownloader
