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
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.infrastructure.storage import capacity
from streamarr.modules.downloads.clients.base import PLAY_NOW
from streamarr.modules.downloads.models.downloader import Downloader
from streamarr.modules.downloads.models.downloads import Download, DownloadStatus
from streamarr.modules.downloads.queries import SUPPORTED_DOWNLOAD
from streamarr.modules.downloads.schemas.downloader import DownloaderStatus
from streamarr.modules.downloads.services.dispatch import promote_existing
from streamarr.modules.downloads.services.download_queue import queue_titles
from streamarr.modules.downloads.services.download_status import (
    ACCESS_DENIED,
    download_phase,
    download_status_value,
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


def needs_promotion(download: Download, priority: int) -> bool:
    """Manual pauses and higher priorities take precedence over a new request."""
    return (
        download_phase(download.status) in DownloadStatus.PROMOTABLE
        and isinstance(getattr(download, "downloader", None), Downloader)
        and download.downloader.type.lower() in WEBHOOK_DOWNLOADERS.values()
        and download.priority < priority
    )


async def prioritize_playback(
    db: AsyncSession, download: Download, *, priority: int = PLAY_NOW
) -> None:
    """Raise the stored priority first, including during an interrupted dispatch."""
    if not needs_promotion(download, priority):
        return
    result = await db.execute(
        update(Download)
        .where(
            Download.guid == download.guid,
            Download.priority < priority,
            func.lower(Download.status).in_(DownloadStatus.PROMOTABLE),
        )
        .values(priority=priority)
        .returning(Download.downloader_id, Download.external_id)
        .execution_options(synchronize_session="fetch")
    )
    changed = result.first()
    await db.commit()
    if (
        not changed
        or not changed.external_id
        or changed.downloader_id != download.downloader.guid
    ):
        return
    try:
        client = DownloaderService.get_client(download.downloader)
    except (ValueError, RuntimeError):
        logger.debug("Promotion pending until downloader configuration is available")
        return
    try:
        await promote_existing(client, changed.external_id, priority)
    finally:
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


async def _current_processing(download: Download) -> dict[str, Any] | None:
    target = getattr(download, "downloader", None)
    if (
        not isinstance(target, Downloader)
        or target.type.lower() != WEBHOOK_DOWNLOADERS["usenet"]
        or not download.external_id
    ):
        return None
    client = None
    try:
        client = DownloaderService.get_client(target)
        async with asyncio.timeout(0.7):
            return await client.get_processing(download.external_id)
    except Exception:
        logger.debug("Post-processing state unavailable for %s", download.guid)
        return None
    finally:
        if client is not None:
            await _close(client)


async def playback_download_state(download: Download) -> dict[str, Any]:
    """Use one snapshot for the initial play response and subsequent polls."""
    phase = await playback_download_phase(download)
    if phase == "pending" and download.error_reason:
        phase = (
            "indexer_denied"
            if download.error_reason in ACCESS_DENIED
            else "retrying_submission"
        )
    importing = phase == "importing"
    progress: float | None = 100.0 if importing else download.progress or 0.0
    speed = None
    if phase in ("downloading", "in_progress"):
        if processing := await _current_processing(download):
            # The transfer total includes unused repair blocks. It is not
            # the percentage of the archive already unpacked.
            phase = processing["phase"]
            progress = processing.get("progress")
        if phase in ("downloading", "in_progress", "recovering"):
            speed = getattr(download, "speed_bps", None)
    return {
        "download_status": "importing" if importing else download.status,
        "download_phase": phase,
        "download_progress": progress,
        "download_speed_bps": speed if type(speed) is int and speed > 0 else None,
        "download_status_detail": download.error_reason,
    }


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
                    downloader.guid,
                    type(exc).__name__,
                )
        return clients

    async def _status_counts(
        self, unavailable: set[UUID] | None = None
    ) -> dict[str, int]:
        status = func.lower(Download.status)
        query = select(status, func.count()).where(
            SUPPORTED_DOWNLOAD, status.in_(_ACTIVE_STATUSES)
        )
        if unavailable:
            query = query.where(Download.downloader_id.in_(unavailable))
        rows = await self.db.execute(query.group_by(status))
        counts = dict.fromkeys(_QUEUE_STATUSES, 0)
        for state, count in rows.tuples():
            counts[_QUEUE_ALIASES.get(state, state)] += count
        return counts

    @staticmethod
    async def _snapshot(
        downloader: Downloader, client: DownloaderClient
    ) -> tuple[dict[str, Any], list[dict[str, Any]] | None]:
        # Only the independent HTTP requests run in parallel. Never share
        # the database session between tasks or include endpoint URLs in errors.
        try:
            control, jobs = await asyncio.gather(
                asyncio.wait_for(client.get_control(), timeout=3),
                asyncio.wait_for(client.get_downloads(), timeout=3),
                return_exceptions=True,
            )
        finally:
            await _close(client)
        reachable = isinstance(control, dict)
        paused = control.get("paused") if isinstance(control, dict) else None
        if isinstance(paused, bool):
            _queue_paused[downloader.guid] = paused
        available = isinstance(jobs, list)
        return {
            "label": downloader.label,
            "type": downloader.type,
            "paused": paused,
            "speed_limit_kbps": control.get("speed_limit_kbps")
            if isinstance(control, dict)
            else None,
            "reachable": reachable,
            "error": None if reachable and available else "Queue status unavailable",
        }, jobs if isinstance(jobs, list) else None

    async def overview(self, limit: int | None = None) -> dict[str, Any]:
        """Queue state plus live job figures, ready for the UI."""
        downloaders: list[dict[str, Any]] = []
        active: list[dict[str, Any]] = []
        speed_total = 0
        unavailable: set[UUID] = set()
        clients = await self._clients()
        snapshots = await asyncio.gather(
            *(self._snapshot(downloader, client) for downloader, client in clients)
        )
        for (downloader, _), (entry, jobs) in zip(clients, snapshots, strict=True):
            downloaders.append(entry)
            if jobs is None:
                unavailable.add(downloader.guid)
                continue
            for job in jobs:
                state = download_status_value(job.get("status")) or ""
                status = _QUEUE_ALIASES.get(state, state)
                if status not in _QUEUE_STATUSES:
                    continue
                paused_by_queue = entry["paused"] and status == "downloading"
                if paused_by_queue:
                    status = "paused"
                try:
                    speed = (
                        int(job.get("speed_bps") or 0) if status == "downloading" else 0
                    )
                    progress = float(job.get("progress") or 0)
                    downloaded = int(job.get("downloaded_bytes") or 0)
                    total = int(job.get("total_bytes") or 0)
                except (ValueError, TypeError, OverflowError):
                    continue
                if not 0 <= progress <= 100 or min(downloaded, total, speed) < 0:
                    continue
                processing = job.get("processing") if status == "downloading" else None
                if processing and processing["phase"] != "recovering":
                    speed = 0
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
                        **({"paused_by_queue": True} if paused_by_queue else {}),
                        "progress": progress,
                        "speed_bps": speed,
                        **({"processing": processing} if processing else {}),
                        "downloaded_bytes": downloaded,
                        "total_bytes": total,
                        "downloader": downloader.label,
                        "downloader_guid": downloader.guid,
                    }
                )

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
            await self._status_counts(unavailable)
            if unavailable or not clients
            else dict.fromkeys(_QUEUE_STATUSES, 0)
        )
        for job in active:
            counts[job["status"]] += 1
        preview = active[:limit]
        # The dashboard requests the full queue but only displays running jobs.
        ids = [
            row["id"]
            for row in preview
            if row["id"] and (limit is not None or row["status"] == "downloading")
        ]
        titles = await queue_titles(self.db, ids) if ids else {}
        for row in preview:
            key = (row["downloader_guid"], row["id"])
            row["name"] = titles.get(key) or row["name"]
        return {
            "counts": counts,
            "speed_bps": speed_total,
            "paused": all(d["paused"] for d in controllable) if controllable else None,
            "downloaders": downloaders,
            "jobs": preview,
        }

    async def protect_storage(self) -> None:
        blocked = await capacity.download_blockers()
        if not blocked:
            return
        logger.warning("Pausing downloads for storage protection: %s", blocked)
        await self.pause_all()

    @staticmethod
    async def status(
        downloader: Downloader, *, require_provider: bool = False
    ) -> DownloaderStatus:
        """One authenticated snapshot. Only retention needs an NNTP readiness check."""
        client = DownloaderService.get_client(downloader)
        try:
            async with asyncio.timeout(4):
                if require_provider:
                    await client.require_configured_provider()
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
                entry["error"] = "Queue control unavailable"
                logger.warning(
                    "Queue %s failed for %s: %s",
                    action,
                    downloader.guid,
                    type(exc).__name__,
                )
            results.append(entry)
        return {"action": action, "downloaders": results}

    @staticmethod
    async def set_speed_limit(downloader: Downloader, kbps: int) -> None:
        client = DownloaderService.get_client(downloader)
        try:
            async with asyncio.timeout(5):
                await client.set_speedlimit(kbps)
        finally:
            await _close(client)


async def _close(client: Any) -> None:
    try:
        await client.close()
    except Exception as exc:  # noqa: BLE001 - best effort
        logger.debug("Downloader client close failed (%s)", type(exc).__name__)
