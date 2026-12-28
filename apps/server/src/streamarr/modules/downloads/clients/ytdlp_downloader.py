"""Use the existing downloader contract with catalog-bound provider identities."""

from typing import Any
from uuid import UUID

import httpx
from pydantic import ValidationError

from streamarr.modules.downloads.clients.base import HttpDownloader
from streamarr.modules.downloads.schemas.downloader import YTDLP_ENDPOINT
from streamarr.modules.downloads.schemas.youtube import Inspection, Kind, SongHit


class YtdlpDownloader(HttpDownloader):
    mount = "ytdlp"
    statuses = {**HttpDownloader.statuses, "paused": "Paused", "cancelled": "Cancelled"}

    def __init__(self) -> None:
        super().__init__(YTDLP_ENDPOINT)

    def get_name(self) -> str:
        return "ytdlp_downloader"

    async def _metadata(self, action: str, body: dict, seconds: int) -> dict:
        response = await self.client.post(
            f"{self.base_url}/api/{action}",
            json=body,
            timeout=httpx.Timeout(seconds, connect=3),
        )
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, dict):
            raise ValueError("Invalid metadata response")
        return data

    async def search(self, query: str) -> list[SongHit]:
        body = await self._metadata("search", {"query": query}, 23)
        items = body.get("items")
        if not isinstance(items, list) or len(items) > 12:
            raise ValueError("Invalid search items")
        hits = []
        for candidate in items:
            try:
                hits.append(SongHit.model_validate(candidate))
            except ValidationError:
                continue
        return hits

    async def inspect(self, video: str, kind: Kind) -> Inspection:
        data = await self._metadata("inspect", {"source_id": video, "kind": kind}, 55)
        result = Inspection.model_validate(data)
        if result.metadata.source_id != video or result.metadata.kind != kind:
            raise ValueError("Unexpected identity")
        return result

    async def submit(
        self, job: UUID, inspection: Inspection, priority: int
    ) -> dict[str, Any]:
        selection = {
            "source": {
                "source_id": inspection.metadata.source_id,
                "kind": inspection.metadata.kind,
            },
            "fingerprint": inspection.fingerprint,
        }
        return await self._create_job(
            {"selection": selection}, {"job_id": job, "priority": priority}
        )

    async def add_by_url(self, url: str, **kwargs) -> dict[str, Any]:
        raise ValueError("Use the selected recording, not an arbitrary URL")

    async def pause_download(self, download_id: str) -> Any:
        return await self._request("POST", f"/api/jobs/{UUID(str(download_id))}/pause")

    async def resume_job(self, download_id: str) -> Any:
        return await self._request("POST", f"/api/jobs/{UUID(str(download_id))}/resume")

    def _download(self, job: dict[str, Any]) -> dict[str, Any]:
        return {**super()._download(job), "speed_bps": job.get("speed_bps", 0)}
