"""Trailer downloads share queue operations but cannot become movie files."""

import asyncio
import hashlib
import json
from uuid import uuid4

import httpx
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from streamarr.modules.downloads.clients.ytdlp_downloader import YtdlpDownloader
from streamarr.modules.downloads.models.downloader import Downloader
from streamarr.modules.downloads.models.downloads import Download, DownloadStatus
from streamarr.modules.downloads.models.trailer import TrailerAsset
from streamarr.modules.downloads.queries import youtube_service
from streamarr.modules.downloads.schemas.youtube import (
    Inspection,
    Submission,
    TrailerRequest,
    source_id,
)
from streamarr.modules.downloads.services.dispatch import lock_submission
from streamarr.modules.media.models.media import MediaItem, MediaType
from streamarr.modules.media.services.normalizers import _trailer_candidates

TRAILER = "TRAILER"


def has_trailer(item, video: str, variant: dict) -> bool:
    if item.media_type not in (MediaType.MOVIES, MediaType.SHOWS, MediaType.EPISODES):
        return False
    for row in _trailer_candidates(item):
        try:
            if source_id(row["url"]) == video and all(
                row.get(k) == v for k, v in variant.items()
            ):
                return True
        except ValueError:
            continue
    return False


async def dispatch(db, job) -> bool:
    if job.type != TRAILER or job.status != DownloadStatus.PENDING:
        return False
    asset = await db.get(TrailerAsset, job.guid)
    target = await db.scalar(
        youtube_service().where(Downloader.guid == job.downloader_id)
    )
    if (
        not target
        or not asset
        or not asset.slot
        or not await lock_submission(db, job, target)
    ):
        return False
    client = YtdlpDownloader()
    try:
        inspection = Inspection.model_validate(asset.inspection)
        if (
            inspection.metadata.kind != "trailer"
            or inspection.metadata.source_id != asset.source_id
        ):
            raise ValueError("Invalid trailer metadata")
        await client.submit(job.guid, inspection, job.priority)
    except (ValueError, httpx.HTTPError):
        job.error_reason = "Awaiting trailer download acknowledgement"
    else:
        job.status = DownloadStatus.QUEUED
        job.error_reason = None
    finally:
        await client.close()
    await db.commit()
    return job.status == DownloadStatus.QUEUED


async def _inspect(video):
    client = YtdlpDownloader()
    try:
        result = await client.inspect(video, "trailer")
        if result.metadata.duration_ms > 600000:
            raise HTTPException(422, "unsupported_source")
        return result
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code in {422, 429}:
            raise HTTPException(
                exc.response.status_code,
                "unsupported_source"
                if exc.response.status_code == 422
                else "provider_busy",
            ) from None
        raise HTTPException(503, "provider_unavailable") from None
    except (httpx.HTTPError, ValueError):
        raise HTTPException(503, "provider_unavailable") from None
    finally:
        await client.close()


async def pending(db, item_guid):
    """Expose queue state to administrators without publishing private job IDs."""
    return (
        await db.scalars(
            select(TrailerAsset)
            .join(Download, Download.guid == TrailerAsset.guid)
            .where(
                TrailerAsset.item_guid == item_guid,
                TrailerAsset.slot.is_not(None),
                TrailerAsset.imported_at.is_(None),
                Download.status.not_in(DownloadStatus.TERMINAL),
            )
        )
    ).all()


async def _reserve(db, slot, asset, job):
    from streamarr.modules.downloads.services.source_files import local_path

    old = await db.scalar(
        select(TrailerAsset).where(TrailerAsset.slot == slot).with_for_update()
    )
    if old:
        current = await db.get(Download, old.guid)
        if current and current.status not in DownloadStatus.TERMINAL:
            return current
        if old.imported_at and await asyncio.to_thread(local_path, old.guid, "trailer"):
            raise HTTPException(409, "trailer_already_available")
        old.slot = None
        await db.flush()
    db.add_all([asset, job])
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(409, "source_pending") from None
    return job


async def enqueue(db, actor, item, request: TrailerRequest) -> Submission:
    variant = request.model_dump(exclude={"source_id"})
    video = request.source_id
    if not has_trailer(item, video, variant):
        raise HTTPException(422, "trailer_not_listed")
    service = await db.scalar(youtube_service().limit(1))
    if not service:
        raise HTTPException(409, "provider_disabled")
    target = service.guid
    guid = item.guid
    await db.commit()
    inspection = await _inspect(video)
    item = await db.scalar(
        select(MediaItem)
        .where(MediaItem.guid == guid)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if (
        not item
        or not has_trailer(item, video, variant)
        or not await db.scalar(youtube_service().where(Downloader.guid == target))
    ):
        raise HTTPException(409, "source_changed")
    slot = hashlib.sha256(
        json.dumps([str(guid), video, variant], sort_keys=True).encode()
    ).hexdigest()
    asset = TrailerAsset(
        guid=uuid4(),
        item_guid=guid,
        slot=slot,
        source_id=video,
        variant=variant,
        inspection=inspection.model_dump(),
    )
    job = Download(
        guid=asset.guid,
        title=f"{item.title} · Trailer · {inspection.metadata.title}",
        type=TRAILER,
        downloader_id=target,
        status=DownloadStatus.PENDING,
        user_guid=actor,
    )
    current = await _reserve(db, slot, asset, job)
    if current is job:
        await dispatch(db, job)
    return Submission(guid=current.guid, status=current.status)
