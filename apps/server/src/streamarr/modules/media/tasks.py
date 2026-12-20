import logging

from streamarr.core.database import sessionmanager
from streamarr.infrastructure.messaging.broker import broker

# Unified media models
from streamarr.modules.media.models.media import (
    MediaItem,
)

logger = logging.getLogger(__name__)


@broker.task(task_name="streamarr.worker:probe_media_file")
async def probe_media_file(media_file_guid: str) -> dict:
    """
    Worker task to probe a unified MediaFile and update its probe_data.

    This is the new unified probe task that works with the MediaFile model
    from the unified media system.
    """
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

            if not probe_data:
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
