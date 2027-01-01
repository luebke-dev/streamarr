"""Base class for streamarr downloaders."""

from abc import ABC, abstractmethod
from typing import Any
from uuid import UUID

import httpx

from streamarr.infrastructure.http.http import make_async_client
from streamarr.infrastructure.storage.download_paths import map_download_path
from streamarr.modules.downloads.service_auth import DownloaderAuth

# Reserved by the shared Rust scheduler above normal priorities (1–8).
NORMAL = 5
PREFETCH = 9
PLAY_NOW = 10

# Keep a signed GET (including query string) below common proxy URI limits.
JOB_RESULTS_LIMIT = 128


class JobFinished(ValueError):
    """The named job finished before a pause or resume could take effect."""

    def __init__(self, status: str):
        self.status = status
        super().__init__(f"Download already {status}")


def terminal_status(job: object, job_id: str) -> str | None:
    """A missing entry, a similar name or another ID never proves completion."""
    if isinstance(job, dict) and job.get("id") == job_id:
        status = job.get("status")
        if isinstance(status, str) and status in ("completed", "failed", "cancelled"):
            return status
    return None


class HttpDownloader(ABC):
    """JSON transport shared by Streamarr's internal downloader services."""

    @abstractmethod
    async def add_by_url(self, url: str, **kwargs) -> dict[str, Any]:
        """Add a download by URL. Returns dict with external ID."""
        pass

    def get_name(self) -> str:
        return f"{self.mount}_downloader"

    async def _change_job(self, download_id: str, *, paused: bool) -> dict[str, Any]:
        job_id = str(UUID(str(download_id)))
        action = "pause" if paused else "resume"
        try:
            job = await self._request("POST", f"/api/jobs/{job_id}/{action}")
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code != 404:
                raise
            # A restarted service may only keep the job in its history.
            # A read can explain a refusal but can never acknowledge a change.
            if status := terminal_status(await self.get_job(job_id), job_id):
                raise JobFinished(status) from None
            raise
        if status := terminal_status(job, job_id):
            raise JobFinished(status)
        expected = ("paused",) if paused else ("queued", "downloading")
        if (
            not isinstance(job, dict)
            or job.get("id") != job_id
            or job.get("status") not in expected
        ):
            raise ValueError(f"Downloader did not acknowledge job {action}")
        return job

    async def pause_download(self, download_id: str) -> dict[str, Any]:
        return await self._change_job(download_id, paused=True)

    async def resume_job(self, download_id: str) -> dict[str, Any]:
        return await self._change_job(download_id, paused=False)

    async def _change_queue(self, paused: bool) -> dict[str, Any]:
        action = "pause" if paused else "resume"
        data = await self._request("POST", f"/api/control/{action}")
        if not isinstance(data, dict) or data.get("paused") is not paused:
            raise ValueError("Downloader did not acknowledge the queue state")
        return data

    async def pause_queue(self) -> dict[str, Any]:
        return await self._change_queue(True)

    async def resume_queue(self) -> dict[str, Any]:
        return await self._change_queue(False)

    async def get_control(self) -> dict[str, Any]:
        """Lightweight pause state used by playback and the global queue."""
        data = await self._request("GET", "/api/control")
        if not isinstance(data, dict) or not isinstance(data.get("paused"), bool):
            raise ValueError("Invalid downloader control state")
        return {
            "paused": data["paused"],
            "speed_limit_kbps": data.get("speed_limit_kbps"),
        }

    async def require_configured_provider(self) -> None:
        """Check any provider credentials required in addition to the downloader."""
        return None

    async def get_processing(self, external_id: str) -> dict[str, Any] | None:
        """Return a live post-processing phase for clients that report one."""
        return None

    async def get_status(self) -> dict[str, Any]:
        data = await self._request("GET", "/api/status")
        if not isinstance(data, dict):
            raise ValueError("Invalid downloader status")
        return data

    async def set_speedlimit(self, limit_kbps: int) -> None:
        """All services accept KiB/s. Zero explicitly removes a cap."""
        result = await self._request(
            "POST", "/api/control/speedlimit", json={"kbps": limit_kbps}
        )
        saved = result.get("speed_limit_kbps") if isinstance(result, dict) else None
        if type(saved) is not int or saved != limit_kbps:
            raise ValueError("Downloader did not acknowledge the speed limit")

    mount: str
    statuses = {
        "queued": "Queued",
        "downloading": "Downloading",
        "completed": "Completed",
        "paused": "Paused",
        "cancelled": "Cancelled",
        "failed": "Failed",
    }

    def __init__(self, base_url: str, *, verify_ssl: bool = True):
        self.base_url = base_url.rstrip("/")
        self.client = make_async_client(
            verify=verify_ssl,
            auth=DownloaderAuth(self.mount),
            trust_env=False,
            follow_redirects=False,
        )

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json: dict | None = None,
        params: dict | None = None,
    ) -> dict[str, Any] | list[dict[str, Any]]:
        response = await self.client.request(
            method=method,
            url=f"{self.base_url}{path}",
            json=json,
            params=params,
        )
        response.raise_for_status()
        return response.json()

    async def close(self) -> None:
        await self.client.aclose()

    @classmethod
    def _map_path(cls, path: str) -> str:
        return map_download_path(cls.mount, path)

    @classmethod
    def _map_status(cls, status: str) -> str:
        return cls.statuses.get(status, status)

    async def _create_job(self, payload: dict, options: dict) -> dict[str, Any]:
        for key in ("category", "priority"):
            if key in options:
                payload[key] = options[key]
        if "job_id" in options:
            payload["job_id"] = str(UUID(str(options["job_id"])))
        result = await self._request("POST", "/api/jobs", json=payload)
        if not isinstance(result, dict):
            raise ValueError("Invalid job acknowledgement")
        if "job_id" in payload and result.get("id") != payload["job_id"]:
            raise ValueError("Unexpected job ID from internal downloader")
        return result

    async def get_job(self, job_id: str) -> dict[str, Any]:
        job = await self._request("GET", f"/api/jobs/{job_id}")
        if not isinstance(job, dict):
            raise ValueError("Invalid job details")
        return job

    async def get_job_results(self, ids: list[str]) -> dict[str, str]:
        """Only signed, ID-scoped terminal summaries, never files or release text."""
        if not 1 <= len(ids) <= JOB_RESULTS_LIMIT:
            raise ValueError("Invalid job result batch size")
        requested = {str(UUID(value)) for value in ids}
        results = await self._request(
            "GET", "/api/status/jobs", params={"ids": ",".join(sorted(requested))}
        )
        if not isinstance(results, dict):
            raise ValueError("Invalid job results")
        return {
            key: value
            for key, value in results.items()
            if key in requested
            and value in ("completed", "failed", "cancelled", "missing_segments")
        }

    async def promote_job(self, job_id: str, *, priority: int = PLAY_NOW) -> bool:
        """Boost the existing transfer without resuming paused jobs."""
        level = {PREFETCH: "prefetch", PLAY_NOW: "play_now"}[priority]
        job = await self._request(
            "POST", f"/api/jobs/{UUID(str(job_id))}/promote", params={"priority": level}
        )
        return (
            isinstance(job, dict)
            and isinstance(job.get("priority"), int)
            and job["priority"] >= priority
        )

    async def get_downloads(self) -> list[dict[str, Any]]:
        """Fetch current work only. The status route carries aggregate history."""
        jobs = await self._request("GET", "/api/jobs", params={"active_only": "true"})
        if not isinstance(jobs, list) or not all(isinstance(job, dict) for job in jobs):
            raise ValueError("Invalid downloader queue")
        return [self._download(job) for job in jobs]

    def _download(self, job: dict[str, Any]) -> dict[str, Any]:
        return {
            "external_id": job.get("id"),
            "name": job.get("name") or job.get("track_id") or "",
            "total_bytes": job.get("total_bytes", 0),
            "downloaded_bytes": job.get("downloaded_bytes", 0),
            "priority": job.get("priority"),
            "status": self._map_status(job.get("status", "unknown")),
            "progress": job.get("progress", 0),
            "timeleft": 0,
            "speed_bps": job.get("speed_bps", 0),
        }

    async def remove(self, download_id: str | list[str]) -> None:
        for job_id in download_id if isinstance(download_id, list) else [download_id]:
            await self._request("DELETE", f"/api/jobs/{job_id}")
