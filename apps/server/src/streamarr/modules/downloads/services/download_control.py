"""Queue-level control for the configured downloaders.

The per-download actions (pause/resume one item) live in ``DownloadService``.
This module is the operator-facing counterpart: pause *everything*, resume
everything, cap the rate, and report what the queues are doing right now — the
data behind the downloads page.

Pausing works on the downloader, not by rewriting ``download.status``: the
status column is refreshed from the client anyway, and inventing a "paused"
state would fight the partial unique index that keeps one active row per
release link.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Literal
from uuid import UUID

from cachetools import TTLCache
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.downloads.models.downloader import Downloader
from streamarr.modules.downloads.models.downloads import Download
from streamarr.modules.downloads.queries import SUPPORTED_DOWNLOAD
from streamarr.modules.downloads.schemas.downloader import DownloaderStatus
from streamarr.modules.downloads.services.download import DownloadService
from streamarr.modules.downloads.services.download_status import (
    download_phase,
    download_status_value,
    note_playback_request,
)
from streamarr.modules.downloads.services.downloader import (
    WEBHOOK_DOWNLOADERS,
    DownloaderClient,
    DownloaderService,
)

logger = logging.getLogger(__name__)

# Keep the live queue and its database fallback in the same three groups.
_QUEUE_STATUSES = ("queued", "downloading", "paused")
_QUEUE_ALIASES = {"pending": "queued", "in_progress": "downloading"}
_ACTIVE_STATUSES = (*_QUEUE_STATUSES, *_QUEUE_ALIASES)
_queue_paused: TTLCache[UUID, bool] = TTLCache(maxsize=128, ttl=3)
_promoted: TTLCache[tuple[UUID, str], bool] = TTLCache(maxsize=2048, ttl=900)


async def prioritize_playback(media_id: UUID, download: Download | None = None) -> None:
    """Only Play may preempt background jobs. Availability checks never do."""
    if download is None:
        await note_playback_request(media_id)
        return
    if download_phase(download.status) not in {
        "queued",
        "pending",
        "downloading",
        "in_progress",
    }:
        return
    downloader = getattr(download, "downloader", None)
    if (
        not isinstance(downloader, Downloader)
        or (downloader.type or "").lower() not in WEBHOOK_DOWNLOADERS.values()
    ):
        return
    job = download.external_id
    if job and (downloader.guid, job) in _promoted:
        return
    await note_playback_request(media_id)
    if not job:
        return
    client = None
    try:
        client = DownloaderService.get_client(downloader)
        async with asyncio.timeout(1):
            if await client.promote_job(job):
                _promoted[downloader.guid, job] = True
    except Exception:
        # Older/offline downloaders still own the transfer. Never re-submit it.
        logger.debug("Could not promote job on downloader %s", downloader.guid)
    finally:
        if client is not None:
            await _close(client)


async def playback_download_phase(download: Download) -> str | None:
    """Include the active client's queue pause without modifying a job."""
    phase = download_phase(download.status)
    if phase not in _ACTIVE_STATUSES or phase == "paused":
        return phase
    downloader = getattr(download, "downloader", None)
    if not isinstance(downloader, Downloader):
        return phase
    paused = _queue_paused.get(downloader.guid)
    if paused is None:
        client = None
        try:
            # Only read the lightweight control endpoint. A full history can
            # contain thousands of entries and is irrelevant to the player.
            client = DownloaderService.get_client(downloader)
            async with asyncio.timeout(0.7):
                control = await client.get_control()
            paused = bool(control and control.get("paused"))
            _queue_paused[downloader.guid] = paused
        except Exception:
            logger.debug("Queue state unavailable for %s", downloader.guid)
        finally:
            if client is not None:
                await _close(client)
    return "paused" if paused else phase


class DownloadControlService:
    """Aggregate queue control across every configured downloader."""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def _clients(self) -> list[tuple[Downloader, Any]]:
        rows = await DownloaderService(self.db).get_models()
        clients: list[tuple[Downloader, Any]] = []
        for downloader in rows:
            try:
                clients.append((downloader, DownloaderService.get_client(downloader)))
            except Exception as exc:  # noqa: BLE001 - one broken client must not hide the rest
                logger.warning(
                    "Queue control: cannot build client for %s: %s",
                    downloader.label,
                    exc,
                )
        return clients

    async def _status_counts(self) -> dict[str, int]:
        status = func.lower(Download.status)
        rows = await self.db.execute(
            select(status, func.count())
            .where(SUPPORTED_DOWNLOAD, status.in_(_ACTIVE_STATUSES))
            .group_by(status)
        )
        counts = dict.fromkeys(_QUEUE_STATUSES, 0)
        for state, count in rows.tuples():
            counts[_QUEUE_ALIASES.get(state, state)] += count
        return counts

    async def overview(self, limit: int | None = None) -> dict[str, Any]:
        """Queue state plus live job figures, ready for the UI."""
        downloaders: list[dict[str, Any]] = []
        active: list[dict[str, Any]] = []
        speed_total = 0

        for downloader, client in await self._clients():
            entry: dict[str, Any] = {
                "label": downloader.label,
                "type": downloader.type,
                "paused": None,
                "speed_limit_kbps": None,
                "reachable": False,
                "error": None,
            }
            try:
                control = await client.get_control()
                entry["reachable"] = True
                if control:
                    entry["paused"] = control.get("paused")
                    if isinstance(entry["paused"], bool):
                        _queue_paused[downloader.guid] = entry["paused"]
                    entry["speed_limit_kbps"] = control.get("speed_limit_kbps")
            except Exception as exc:  # noqa: BLE001 - report, don't fail the page
                entry["error"] = str(exc)[:200]
                logger.debug("Queue control: %s unreachable: %s", downloader.label, exc)

            try:
                for job in await client.get_downloads():
                    state = download_status_value(job.get("status")) or ""
                    status = _QUEUE_ALIASES.get(state, state)
                    if status not in _QUEUE_STATUSES:
                        continue
                    if entry["paused"] and status == "downloading":
                        status = "paused"
                    speed = (
                        int(job.get("speed_bps") or 0) if status == "downloading" else 0
                    )
                    speed_total += speed
                    active.append(
                        {
                            "id": str(
                                job.get("external_id")
                                or job.get("id")
                                or job.get("guid")
                                or ""
                            ),
                            "name": job.get("name") or job.get("title") or "",
                            "status": status,
                            "progress": float(job.get("progress") or 0),
                            "speed_bps": speed,
                            "downloaded_bytes": int(job.get("downloaded_bytes") or 0),
                            "total_bytes": int(job.get("total_bytes") or 0),
                            "downloader": downloader.label,
                            "_client": downloader.guid,
                        }
                    )
            except Exception as exc:  # noqa: BLE001
                entry["error"] = str(exc)[:200]
                logger.debug(
                    "Queue control: list failed for %s: %s", downloader.label, exc
                )

            downloaders.append(entry)
            await _close(client)

        controllable = [d for d in downloaders if d["paused"] is not None]
        active.sort(
            key=lambda j: (
                j["status"] != "downloading",
                -j["progress"],
                j["downloader"],
                j["id"],
            )
        )
        # A stopped client can report frozen transfers as "downloading".
        # Keep the badges and the visible rows on the same live snapshot.
        counts = (
            {
                status: sum(job["status"] == status for job in active)
                for status in _QUEUE_STATUSES
            }
            if any(not entry["error"] for entry in downloaders)
            else await self._status_counts()
        )
        preview = active[:limit]
        # The dashboard requests the full queue but only displays running jobs.
        ids = [
            row["id"]
            for row in preview
            if row["id"] and (limit is not None or row["status"] == "downloading")
        ]
        titles = await DownloadService(self.db).queue_titles(ids) if ids else {}
        for row in preview:
            key = (row.pop("_client"), row["id"])
            row["name"] = titles.get(key) or row["name"]
        return {
            "counts": counts,
            "speed_bps": speed_total,
            "paused": all(d["paused"] for d in controllable) if controllable else None,
            "downloaders": downloaders,
            "jobs": preview,
        }

    async def protect_storage(self) -> None:
        from streamarr.modules.storage.services.storage_cleanup import download_blockers

        blocked = await download_blockers()
        if not blocked:
            return
        logger.warning("Pausing downloads for storage protection: %s", blocked)
        await self.pause_all()

    @staticmethod
    async def status(downloader: Downloader) -> DownloaderStatus:
        """One authenticated snapshot. Do not fetch payloads or job history."""
        client = DownloaderService.get_client(downloader)
        try:
            async with asyncio.timeout(4):
                result = DownloaderStatus.model_validate(await client.get_status())
            if downloader.guid is not None:
                _queue_paused[downloader.guid] = result.paused
            return result
        finally:
            await _close(client)

    @staticmethod
    async def _change(
        downloader: Downloader,
        client: DownloaderClient,
        action: Literal["pause", "resume"],
    ) -> None:
        try:
            async with asyncio.timeout(10):
                if action == "pause":
                    await client.pause_queue()
                else:
                    await client.resume_queue()
            _queue_paused[downloader.guid] = action == "pause"
        finally:
            await _close(client)

    @staticmethod
    async def change_queue(
        downloader: Downloader, action: Literal["pause", "resume"]
    ) -> None:
        await DownloadControlService._change(
            downloader, DownloaderService.get_client(downloader), action
        )

    async def pause_all(self) -> dict[str, Any]:
        return await self._apply("pause")

    async def resume_all(self) -> dict[str, Any]:
        return await self._apply("resume")

    async def _apply(self, action: Literal["pause", "resume"]) -> dict[str, Any]:
        results: list[dict[str, Any]] = []
        for downloader, client in await self._clients():
            entry: dict[str, Any] = {"label": downloader.label, "ok": False}
            try:
                await self._change(downloader, client, action)
                entry["ok"] = True
            except Exception as exc:  # noqa: BLE001
                entry["error"] = str(exc)[:200]
                logger.warning(
                    "Queue %s failed for %s: %s", action, downloader.label, exc
                )
            results.append(entry)
        return {"action": action, "downloaders": results}

    async def set_speed_limit(self, kbps: int | None) -> dict[str, Any]:
        limit = None if not kbps or kbps <= 0 else int(kbps)
        results: list[dict[str, Any]] = []
        for downloader, client in await self._clients():
            entry: dict[str, Any] = {"label": downloader.label, "ok": False}
            try:
                if limit is None:
                    await client.set_speedlimit(None)
                else:
                    await client.set_speedlimit(limit)
                entry["ok"] = True
            except NotImplementedError:
                entry["error"] = "downloader does not support a rate cap"
            except Exception as exc:  # noqa: BLE001
                entry["error"] = str(exc)[:200]
                logger.warning("Speed limit failed for %s: %s", downloader.label, exc)
            results.append(entry)
            await _close(client)
        return {"speed_limit_kbps": limit, "downloaders": results}


async def _close(client: Any) -> None:
    try:
        await client.close()
    except Exception as exc:  # noqa: BLE001 - best effort
        logger.debug("Downloader client close failed (%s)", type(exc).__name__)
