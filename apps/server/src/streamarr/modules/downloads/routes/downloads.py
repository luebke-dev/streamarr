import uuid
from datetime import datetime
from typing import Literal

import httpx
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict

from streamarr.api.dependencies import CurrentSuperuser, DatabaseSession
from streamarr.infrastructure.storage import capacity
from streamarr.modules.downloads.clients.base import JobFinished
from streamarr.modules.downloads.services import download_queue
from streamarr.modules.downloads.services.download import DownloadService
from streamarr.modules.downloads.services.download_control import DownloadControlService
from streamarr.modules.downloads.services.download_status import retry_receipts
from streamarr.modules.downloads.services.downloader import DownloaderService
from streamarr.modules.downloads.services.queue_page import QueueQuery, queue_page

router = APIRouter()


class DownloadResponse(BaseModel):
    """Enhanced download response with media details"""

    guid: str
    title: str
    display_title: str
    type: str
    status: str
    priority: int
    status_phase: str | None = None
    status_detail: str | None = None
    downloader_result: (
        Literal["completed", "failed", "missing_segments", "cancelled"] | None
    ) = None
    retry_action: str | None = None
    can_retry_submission: bool = False
    progress: float | None
    # Live download speed in bytes/sec (None when not downloading)
    speed_bps: int | None = None
    # Downloader-side job id, to join live queue state onto this row
    external_id: str | None = None
    # Release size in bytes (None when the link/release is gone)
    size_bytes: int | None = None
    # Navigation info
    media_item_guid: str | None
    media_title: str | None
    # Episode-specific info
    show_title: str | None
    season_number: int | None
    episode_number: int | None
    # Downloader info
    downloader_guid: uuid.UUID | None = None
    downloader_name: str | None
    downloader_type: str | None
    # User who started the download
    user_guid: str | None
    started_by_name: str | None
    created_at: datetime | None
    # Error info for failed downloads
    error_reason: str | None = None

    model_config = ConfigDict(from_attributes=True)


@router.get("")
async def list_downloads(
    db: DatabaseSession,
    current_user: CurrentSuperuser,
    user_guid: uuid.UUID | None = None,
    limit: int | None = Query(None, ge=1, le=100),
):
    """List all downloads with media information"""
    downloads = await download_queue.list_downloads(
        db, user_guid=user_guid, limit=limit
    )
    await retry_receipts(downloads)
    return [DownloadResponse(**d) for d in downloads]


# ---------------------------------------------------------------------------
# Queue overview and pause controls
# ---------------------------------------------------------------------------


@router.get("/overview")
async def downloads_overview(
    db: DatabaseSession,
    current_user: CurrentSuperuser,
    limit: int | None = Query(None, ge=1, le=100),
):
    """Live queue state: counts, aggregate rate, per-job progress, pause state."""

    return await DownloadControlService(db).overview(limit=limit)


class QueueEntry(DownloadResponse):
    group: str
    live: dict | None


class QueueProgress(BaseModel):
    overview: dict
    updates: list[dict]


class QueuePage(BaseModel):
    items: list[QueueEntry]
    total: int
    groups: dict[str, int]
    overview: dict


@router.get("/queue", response_model=QueuePage | QueueProgress)
async def download_page(
    db: DatabaseSession, current_user: CurrentSuperuser, params: QueueQuery = Query()
):
    """Use one live snapshot for controls, counters, sorting and paged history."""

    overview = await DownloadControlService(db).overview(resolve_titles=False)
    page = await queue_page(db, overview, params)
    if "items" in page:
        await retry_receipts(page["items"])
    return page


@router.post("/control/pause")
async def pause_download_queue(db: DatabaseSession, current_user: CurrentSuperuser):
    """Pause every configured downloader queue."""

    return await DownloadControlService(db).pause_all()


async def _ensure_storage():
    if await capacity.download_blockers():
        raise HTTPException(409, "Check storage before resuming the download queue")


@router.post("/control/resume")
async def resume_download_queue(db: DatabaseSession, current_user: CurrentSuperuser):
    """Resume every configured downloader queue."""

    await _ensure_storage()
    return await DownloadControlService(db).resume_all()


@router.post("/control/{downloader_id}/{action}")
async def control_downloader(
    downloader_id: uuid.UUID,
    action: Literal["pause", "resume"],
    db: DatabaseSession,
    current_user: CurrentSuperuser,
):
    """Change one configured queue without affecting individually paused jobs."""

    downloader = await DownloaderService(db).get_model_by_id(downloader_id)
    if downloader is None:
        raise HTTPException(404, "Downloader not found")
    if action == "resume":
        await _ensure_storage()
    try:
        await DownloadControlService.change_queue(downloader, action)
    except (TimeoutError, httpx.HTTPError, ValueError):
        raise HTTPException(503, "Downloader control unavailable") from None
    return {"paused": action == "pause"}


@router.delete("/{download_id}")
async def delete_download(
    download_id: uuid.UUID, db: DatabaseSession, current_user: CurrentSuperuser
):
    """Delete a download"""
    service = DownloadService(db)
    download = await service.delete(download_id)
    if not download:
        raise HTTPException(status_code=404, detail="Download not found")
    return {"detail": "Download deleted"}


async def _change_download(
    download_id: uuid.UUID, db: DatabaseSession, *, paused: bool
):
    if not paused:
        await _ensure_storage()
    service = DownloadService(db)
    change = service.pause if paused else service.resume
    try:
        download = await change(download_id)
    except JobFinished as exc:
        raise HTTPException(
            409, detail={"code": "download_finished", "status": exc.status}
        ) from None
    except (TimeoutError, httpx.HTTPError, ValueError):
        raise HTTPException(
            502, "Downloader did not confirm the requested state"
        ) from None
    if not download:
        raise HTTPException(404, "Download not found")
    return {
        "detail": "Download paused" if paused else "Download resumed",
        "status": download.status,
    }


@router.post("/{download_id}/retry-submission")
async def retry_submission(
    download_id: uuid.UUID, db: DatabaseSession, current_user: CurrentSuperuser
):
    """Retry a denied indexer request after the admin has restored access."""
    try:
        submitted = await DownloadService(db).retry_denied_submission(download_id)
    except (TimeoutError, httpx.HTTPError, ValueError):
        raise HTTPException(503, "Downloader unavailable") from None
    if not submitted:
        raise HTTPException(409, "Submission not confirmed")
    return {"submitted": True}


@router.post("/{download_id}/pause")
async def pause_download(
    download_id: uuid.UUID, db: DatabaseSession, current_user: CurrentSuperuser
):
    """Pause an in-progress or queued download."""
    return await _change_download(download_id, db, paused=True)


@router.post("/{download_id}/resume")
async def resume_download(
    download_id: uuid.UUID, db: DatabaseSession, current_user: CurrentSuperuser
):
    """Resume a paused download."""
    return await _change_download(download_id, db, paused=False)
