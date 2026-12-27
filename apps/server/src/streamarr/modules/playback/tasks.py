import asyncio
import logging
import uuid

from sqlalchemy import select

from streamarr.core.database import sessionmanager
from streamarr.infrastructure.messaging.broker import broker

# Unified media models
from streamarr.modules.media.models.media import (
    MediaFile,
)

logger = logging.getLogger(__name__)


@broker.task(
    task_name="streamarr.worker:cleanup_trickplay_cache",
    schedule=[{"cron": "30 4 * * *"}],
)  # Daily at 04:30
async def cleanup_trickplay_cache() -> dict:
    """
    Drop cached trickplay sprites that no longer belong to a media file.

    Deleting a file drops its sprites immediately, so this only collects what
    no hook can see: files moved or renamed outside the app, or removed while
    the backend was down.
    """

    from streamarr.modules.playback.services import trickplay
    from streamarr.modules.settings.services.sections import SettingsSections
    from streamarr.modules.storage.models import FileRetention

    logger.info("Starting trickplay cache cleanup")

    try:
        async with sessionmanager.session() as db:
            rows = await db.execute(select(MediaFile.file_path))
            known_paths = [path for (path,) in rows.all() if path]
            retained_keys = await db.scalars(
                select(FileRetention.trickplay_key).where(
                    FileRetention.trickplay_key.is_not(None)
                )
            )
            retained = frozenset(key for key in retained_keys if key)

            settings = await SettingsSections(db).get_transcoding_settings()
            budget = trickplay.bytes_for_gb(settings.get("trickplay_cache_max_gb"))

        result = await asyncio.to_thread(
            trickplay.purge_orphans, known_paths, retained=retained
        )

        if result.get("deferred"):
            return {**result, "evicted": 0}

        # Orphans first: they are worthless, so evicting a usable entry before
        # dropping them would be wasted work.
        evicted = await asyncio.to_thread(
            trickplay.enforce_size_limit, budget, retained=retained
        )
        result["evicted"] = evicted["deleted"]
        result["bytes_freed"] += evicted["bytes_freed"]

        logger.info(
            "Trickplay cache cleanup complete: scanned %s, orphans %s, evicted %s, freed %.1f MB",
            result["scanned"],
            result["deleted"],
            result["evicted"],
            result["bytes_freed"] / 1_048_576,
        )
        return result

    except Exception as e:
        logger.error("Trickplay cache cleanup failed: %s", e, exc_info=True)
        raise


@broker.task(task_name="streamarr.worker:detect_intro_outro_season")
async def detect_intro_outro_season(
    season_guid: str, episode_guid: str | None = None
) -> dict:
    """Detect intros and outros for all episodes in a season using chromaprint."""
    logger.info("Starting intro/outro detection for season %s", season_guid)
    try:
        async with sessionmanager.session() as db:
            from streamarr.modules.music.services.chromaprint import ChromaprintService

            service = ChromaprintService(db)
            result = await service.detect_intros_for_season(
                uuid.UUID(season_guid),
                target=uuid.UUID(episode_guid) if episode_guid else None,
            )
            logger.info(
                "Intro/outro detection complete for season %s: %s", season_guid, result
            )
            return result
    except Exception as e:
        logger.error(
            "Intro/outro detection failed for season %s: %s",
            season_guid,
            e,
            exc_info=True,
        )
        raise


@broker.task(task_name="streamarr.worker:detect_credits_movie")
async def detect_credits_movie(media_item_guid: str) -> dict:
    """Detect credits in a movie using silence/black frame detection."""
    logger.info("Starting credits detection for %s", media_item_guid)
    try:
        async with sessionmanager.session() as db:
            from streamarr.modules.music.services.chromaprint import ChromaprintService

            service = ChromaprintService(db)
            result = await service.detect_credits_for_movie(uuid.UUID(media_item_guid))
            logger.info(
                "Credits detection complete for %s: %s", media_item_guid, result
            )
            return result or {"detected": False}
    except Exception as e:
        logger.error(
            "Credits detection failed for %s: %s", media_item_guid, e, exc_info=True
        )
        raise
