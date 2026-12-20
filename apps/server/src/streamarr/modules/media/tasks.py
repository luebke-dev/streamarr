import logging
import time

from streamarr.core.database import sessionmanager
from streamarr.infrastructure.cache.redis_client import get_redis
from streamarr.infrastructure.messaging.broker import broker

# Unified media models
from streamarr.modules.media.models.media import (
    MediaItem,
)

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
        await probe_media_file.kiq(guid)
    except Exception:
        await redis.delete(key)
        raise
    return True


@broker.task(task_name="streamarr.worker:probe_media_file")
async def probe_media_file(media_file_guid: str) -> dict:
    """Persist metadata and notify waiting players if the probe fails."""
    result = await _probe_media_file(media_file_guid)
    if not result["success"]:
        # An unattended scan must not allocate a status key for every bad file.
        redis = await get_redis()
        await redis.set(_playback_probe_key(media_file_guid), 0, xx=True, ex=30)
    return result


async def _probe_media_file(media_file_guid: str) -> dict:
    from streamarr.modules.artwork.tasks import render_overlay_for_item

    try:
        from streamarr.modules.media.models.media import MediaFile
        from streamarr.modules.media.services.probing import MediaFileService
        from streamarr.modules.playback.services.play import probe_video_full

        async with sessionmanager.session() as db:
            file = await db.get(MediaFile, media_file_guid)

            if not file:
                logger.error("Media file %s not found", media_file_guid)
                return {"success": False, "error": "File not found"}

            logger.info("Probing media file: %s", file.file_path)
            probe_data = await probe_video_full(file.file_path, db)

            if not probe_data or not (
                probe_data.get("audio_streams") or probe_data.get("video_streams")
            ):
                logger.error("Failed to probe media file: %s", file.file_path)
                return {"success": False, "error": "Probe failed"}

            media_file_service = MediaFileService(db)
            file = await media_file_service.update_from_probe_data(
                media_file_guid, probe_data
            )

            # Resolution/codec just changed — re-render the overlay so
            # resolution-based templates (4K/1080p/HEVC badges) pick it up.
            if file and file.media_item_guid:
                try:
                    await render_overlay_for_item.kiq(
                        str(file.media_item_guid), "POSTER"
                    )
                except Exception as exc:
                    logger.debug(
                        "queue overlay render skipped post-probe for %s: %s",
                        file.media_item_guid,
                        exc,
                    )

            # Chapters belong to the canonical item metadata. Trickplay stays
            # in the existing playback-triggered persistent cache subsystem.
            if file and file.media_item_guid:
                from streamarr.modules.playback.services.trickplay import (
                    chapters_from_probe,
                )
                from streamarr.shared.extra_data import load_extra_data

                chapters = chapters_from_probe(probe_data)
                if chapters:
                    item = await db.get(MediaItem, file.media_item_guid)
                    if item:
                        extra = load_extra_data(item)
                        extra["chapters"] = chapters
                        item.extra_data = extra
                        await db.commit()

            result = {
                "success": True,
                "file_guid": media_file_guid,
                "video_streams": len(probe_data.get("video_streams", [])),
                "audio_streams": len(probe_data.get("audio_streams", [])),
                "subtitle_streams": len(probe_data.get("subtitle_streams", [])),
                "width": file.width,
                "height": file.height,
                "codec": file.codec,
                "quality": file.quality,
                "duration": file.duration,
                "file_size": file.file_size,
            }
            logger.info(
                "Successfully probed media file %s: %s", media_file_guid, result
            )
            return result

    except Exception as e:
        logger.error("Error probing media file %s: %s", media_file_guid, e)
        return {"success": False, "error": str(e)}
