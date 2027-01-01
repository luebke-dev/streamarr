"""Check the exact downloader receipt and fully decode before publication."""

import asyncio
import math
import stat
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select

from streamarr.infrastructure.storage.download_paths import map_download_path
from streamarr.modules.computing.services.media_probe import (
    InspectionUnavailable,
    verified_audio,
    verified_trailer,
)
from streamarr.modules.downloads.models.trailer import TrailerAsset
from streamarr.modules.downloads.schemas.youtube import Inspection, source_id
from streamarr.modules.downloads.services import youtube_music
from streamarr.modules.downloads.services.import_delivery import defer_import
from streamarr.modules.media.models.media import MediaItem, MediaType
from streamarr.modules.media.services.normalizers import _trailer_candidates
from streamarr.modules.music.services.tracks import probe_track, similar_duration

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


def filename(kind):
    return {"audio": "recording.m4a", "trailer": "trailer.mp4"}[kind]


def expected_path(guid) -> Path:
    return Path(map_download_path("ytdlp", f"/downloads/{guid}"))


def exact_manifest(job, folder, files):
    if job.type not in (MediaType.SONGS, TRAILER):
        return False
    kind = "audio" if job.type == MediaType.SONGS else "trailer"
    return (
        job.external_id == str(job.guid)
        and folder == str(expected_path(job.guid))
        and files == [filename(kind)]
    )


def local_path(guid, kind) -> Path | None:
    base = expected_path(guid)
    path = base / filename(kind)
    try:
        # Only the configured mount itself may be a symlink.
        if not stat.S_ISDIR(base.lstat().st_mode):
            return None
        info = path.lstat()
        if (
            stat.S_ISREG(info.st_mode)
            and info.st_size > 0
            and path.resolve(strict=True).parent
            == base.parent.resolve(strict=True) / str(guid)
        ):
            return path
    except OSError:
        return None
    return None


async def saved_trailers(db, item) -> list[TrailerAsset]:
    rows = (
        await db.scalars(
            select(TrailerAsset).where(
                TrailerAsset.item_guid == item.guid,
                TrailerAsset.slot.is_not(None),
                TrailerAsset.imported_at.is_not(None),
            )
        )
    ).all()
    return [
        row
        for row in rows
        if has_trailer(item, row.source_id, row.variant)
        and (await asyncio.to_thread(local_path, row.guid, "trailer")) is not None
    ]


def _probe_duration(probe):
    try:
        seconds = float(probe["format"].get("duration") or 0)
        if math.isfinite(seconds) and 0 < seconds < 1203:
            return round(seconds * 1000)
    except (ValueError, TypeError):
        pass
    return 0


def _streams(probe, kind):
    if (
        not probe
        or probe.get("subtitle_streams")
        or probe.get("cover_stream") is not None
    ):
        return False
    audio, video = probe["audio_streams"], probe["video_streams"]
    if len(audio) != 1 or audio[0].get("codec_name") != "aac":
        return False
    if kind == "audio":
        return not video
    if len(video) != 1 or video[0].get("codec_name") != "h264":
        return False
    width, height = video[0].get("width"), video[0].get("height")
    return (
        type(width) is int
        and type(height) is int
        and 0 < width <= 1920
        and 0 < height <= 1080
    )


async def _verify(db, job, path, metadata):
    before = path.lstat()
    probe = await probe_track(path, required=True)
    if not _streams(probe, metadata.kind):
        return None
    duration = _probe_duration(probe)
    check = verified_audio if metadata.kind == "audio" else verified_trailer
    if not similar_duration(duration, metadata.duration_ms) or not await check(
        str(path), duration, db=db
    ):
        return None
    after = path.lstat()
    if (
        local_path(job.guid, metadata.kind) != path
        or before.st_ino != after.st_ino
        or before.st_dev != after.st_dev
        or before.st_size != after.st_size
        or before.st_mtime_ns != after.st_mtime_ns
    ):
        return None
    return probe


async def _reject(importer, job):
    error = "Provider file does not match the selected source or catalog item"
    await importer.downloads.mark_as_failed(job, error)
    return {"success": False, "error": error, "blacklisted": False}


async def _trailer(importer, job, path):
    db = importer.db
    asset = await db.get(TrailerAsset, job.guid)
    if not asset or not asset.slot or job.media_release_link_guid:
        return await _reject(importer, job)
    item = await db.get(MediaItem, asset.item_guid)
    metadata = Inspection.model_validate(asset.inspection).metadata
    if (
        not item
        or metadata.source_id != asset.source_id
        or metadata.kind != "trailer"
        or not has_trailer(item, asset.source_id, asset.variant)
        or not await _verify(db, job, path, metadata)
    ):
        return await _reject(importer, job)
    asset.imported_at = datetime.now(UTC).replace(tzinfo=None)
    await importer.downloads.mark_as_imported(job)
    return {"success": True, "trailer": True, "files_imported": 1}


async def _song(importer, job, path):
    from streamarr.modules.libraries.services.music_import import (
        register_provider_track,
    )

    db = importer.db
    target = await importer.import_target(job)
    if isinstance(target, str):
        return await _reject(importer, job)
    release, item = target
    selection = youtube_music.recording(release, job.media_release_link)
    album = await db.get(MediaItem, item.parent_guid) if item.parent_guid else None
    artist = (
        await db.get(MediaItem, album.parent_guid)
        if album and album.parent_guid
        else None
    )
    credit = youtube_music.verified_credit(
        item, artist.title if artist else "", album.title if album else "", selection
    )
    if not credit:
        return await _reject(importer, job)
    probe = await _verify(db, job, path, selection.inspection.metadata)
    if not probe:
        return await _reject(importer, job)
    result = await register_provider_track(
        db, item, album, path, probe, credit, job, release
    )
    if not result:
        return await _reject(importer, job)
    return await importer.finish_import(job, item, release, result)


async def import_source(importer, job, folder, files):
    db = importer.db
    receipt = job.import_receipt
    if receipt and receipt.get("waiting"):
        return {"success": False, "deferred": True, "blacklisted": False}
    if (
        not receipt
        or folder != receipt.get("path")
        or files != receipt.get("files")
        or not exact_manifest(job, folder, files)
    ):
        return await _reject(importer, job)
    trailer = job.type == TRAILER
    try:
        path = await asyncio.to_thread(
            local_path, job.guid, "trailer" if trailer else "audio"
        )
        if not path:
            expected = Path(folder) / files[0]
            if (
                await asyncio.to_thread(expected.parent.is_symlink)
                or await asyncio.to_thread(expected.is_symlink)
                or await asyncio.to_thread(expected.exists)
            ):
                return await _reject(importer, job)
            return await defer_import(db, job, folder, files)
        return await (
            _trailer(importer, job, path) if trailer else _song(importer, job, path)
        )
    except (OSError, InspectionUnavailable):
        return await defer_import(db, job, folder, files)
    except ValueError:
        return await _reject(importer, job)
