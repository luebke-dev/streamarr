from typing import Any

from streamarr.modules.downloads.clients.base import HttpDownloader


def _processing(value: Any) -> dict[str, Any] | None:
    """Expose just known live metrics, never archive names or tool output."""
    if not isinstance(value, dict):
        return None
    phase = value.get("phase")
    if phase in ("waiting", "finalizing"):
        return {"phase": phase}
    if phase == "extracting":
        done, total = value.get("processed_bytes"), value.get("total_bytes")
        if type(done) is int and type(total) is int and 0 <= done <= total <= 2**53 - 1:
            return {
                "phase": phase,
                "processed_bytes": done,
                "total_bytes": total,
                "progress": 100 * done / total if total else None,
            }
        return {"phase": phase, "progress": None}
    if phase in ("verifying", "repairing", "recovering"):
        progress = value.get("progress")
        if (
            not isinstance(progress, int | float)
            or isinstance(progress, bool)
            or not 0 <= progress <= 100
        ):
            progress = None
        return {"phase": phase, "progress": progress}
    return None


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
        data = await self._create_job(payload, kwargs)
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
        if job.get("status") == "downloading" and (
            phase := _processing(job.get("processing"))
        ):
            row["processing"] = phase
        return row

    async def pause_download(self, download_id: str) -> Any:
        return await self._request("POST", f"/api/jobs/{download_id}/pause")

    async def resume_job(self, download_id: str) -> Any:
        return await self._request("POST", f"/api/jobs/{download_id}/resume")


PLUGIN_CLASS = UsenetDownloader
