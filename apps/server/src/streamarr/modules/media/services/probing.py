"""Media file service for probe data extraction and metadata updates."""

import json
import logging
import math
import time
import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.infrastructure.cache.redis_client import get_redis
from streamarr.infrastructure.messaging.broker import worker_task
from streamarr.modules.media.models.media import MediaFile

logger = logging.getLogger(__name__)


def _playback_probe_key(guid: str) -> str:
    return f"streamarr:playback_probe:{guid}"


async def request_playback_probe(guid: str) -> bool:
    """Share one repair job across players polling the same unprobed file."""
    redis = await get_redis()
    key = _playback_probe_key(guid)
    now = int(time.time())
    # A provider probe can take 120 seconds. Leave time for the worker queue,
    # then report a failed attempt even if the worker has disappeared.
    deadline = await redis.set(key, now + 150, nx=True, ex=180, get=True)
    if deadline is not None:
        return int(deadline) > now
    try:
        await worker_task("probe_media_file").kiq(guid)
    except Exception:
        await redis.delete(key)
        raise
    return True


async def mark_probe_failed(guid: str) -> None:
    redis = await get_redis()
    await redis.set(_playback_probe_key(guid), 0, xx=True, ex=30)


# Height-to-quality mapping thresholds (descending order)
_QUALITY_THRESHOLDS = [
    (2160, "4K"),
    (1080, "1080p"),
    (720, "720p"),
    (480, "480p"),
]
_QUALITY_DEFAULT = "SD"


def metadata_snapshot(file: MediaFile) -> dict:
    """Preserve file-level analysis separately from the active playback inventory."""
    data = {
        k: getattr(file, k)
        for k in (
            "file_size",
            "duration",
            "width",
            "height",
            "codec",
            "bitrate",
            "probe_data",
            "quality",
            "format",
            "quality_rank",
            "quality_score",
            "library_root",
            "chromaprint_raw",
        )
    }
    data["source_release_guid"] = (
        str(file.source_release_guid) if file.source_release_guid else None
    )
    data["library_guid"] = str(file.library_guid) if file.library_guid else None
    return data


async def archived_metadata(db, record):
    data = dict(record.metadata_snapshot)
    if data.get("source_release_guid"):
        from streamarr.modules.media.models.media import MediaRelease

        release = await db.get(MediaRelease, uuid.UUID(data["source_release_guid"]))
        data["source_release_guid"] = release.guid if release else None
    if data["library_guid"]:
        data["library_guid"] = uuid.UUID(data["library_guid"])
    return data


class MediaFileService:
    """Service for managing media file metadata."""

    def __init__(self, db: AsyncSession):
        self.db = db

    @staticmethod
    def quality_from_height(height: int | None) -> str | None:
        """Determine quality label from video height in pixels.

        Returns:
            Quality string (e.g. "1080p") or None if height is not provided.
        """
        if height is None:
            return None
        for threshold, label in _QUALITY_THRESHOLDS:
            if height >= threshold:
                return label
        return _QUALITY_DEFAULT

    async def update_from_probe_data(
        self, media_file_guid: str, probe_data: dict
    ) -> MediaFile:
        """Apply probe data to a MediaFile and persist changes.

        Extracts duration, file_size, bitrate, width, height, codec, and
        quality from the raw ffprobe output and updates the corresponding
        model fields.

        Args:
            media_file_guid: GUID of the MediaFile to update.
            probe_data: Parsed ffprobe output dict with ``format`` and
                ``video_streams`` keys.

        Returns:
            The updated MediaFile instance.

        Raises:
            ValueError: If the media file is not found.
        """
        file = await self.db.get(MediaFile, media_file_guid)
        if not file:
            logger.error("Media file %s not found for probe update", media_file_guid)
            raise ValueError(f"Media file {media_file_guid} not found")

        self.apply_probe_data(file, probe_data)
        await self.db.commit()
        logger.info(
            "Updated media file %s from probe data: quality=%s, duration=%.1fs, codec=%s",
            media_file_guid, file.quality, file.duration or 0, file.codec,
        )
        return file

    @staticmethod
    def apply_probe_data(file: MediaFile, probe_data: dict) -> None:
        """Apply an existing probe inside the caller's import transaction."""
        file.probe_data = json.dumps(probe_data)

        # Extract format-level metadata
        format_info = probe_data.get("format") or {}
        # Individual ffprobe fields can be "N/A" for valid streaming formats.
        # Do not let a missing bitrate discard the other streams or the album.
        try:
            duration = float(format_info.get("duration") or 0)
            if math.isfinite(duration) and duration > 0:
                file.duration = duration
        except (ValueError, TypeError, OverflowError):
            pass
        for key, field, divisor in (("size", "file_size", 1), ("bit_rate", "bitrate", 1000)):
            try:
                value = int(format_info.get(key) or 0)
                if 0 < value < 2**63:
                    setattr(file, field, value // divisor)
            except (ValueError, TypeError, OverflowError):
                continue

        # Extract video stream metadata
        video_streams = probe_data.get("video_streams", [])
        if video_streams:
            first_video = video_streams[0]
            if first_video.get("width"):
                file.width = first_video["width"]
            if first_video.get("height"):
                file.height = first_video["height"]
            if first_video.get("codec_name"):
                file.codec = first_video["codec_name"]
        elif audio := probe_data.get("audio_streams"):
            file.codec = audio[0].get("codec_name") or file.codec
            file.width = file.height = None

        # Derive quality from resolution
        file.quality = MediaFileService.quality_from_height(file.height)
