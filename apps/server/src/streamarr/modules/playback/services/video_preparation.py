"""Prepare video previews and missing markers for an import or a playback."""

import asyncio
import logging
from collections.abc import Coroutine
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.infrastructure.cache.redis_client import get_redis
from streamarr.modules.media.models.media import MediaFile, MediaItem, MediaType
from streamarr.modules.media.services.media_hierarchy import (
    EPISODE,
    is_episode_candidate,
    show_level,
)
from streamarr.modules.playback.schemas.media_marker import PlayerMarker
from streamarr.modules.playback.services.media_marker import (
    MediaMarkerService,
    missing_video_markers,
)
from streamarr.modules.playback.services.source_selection import local_source
from streamarr.modules.transcoding.services.transcode_lifecycle import (
    start_trickplay_container,
)

logger = logging.getLogger(__name__)


async def enqueue_marker_analysis(video_id: UUID, *, season_id: UUID | None) -> None:
    """Share one analysis request across import, local playback and streaming."""
    from streamarr.modules.playback.tasks import (
        detect_credits_movie,
        detect_intro_outro_season,
    )

    redis = await get_redis()
    key = f"markers:on-demand:{video_id}"
    if not await redis.set(key, "1", nx=True, ex=3600):
        return
    try:
        if season_id is None:
            await detect_credits_movie.kiq(str(video_id))
        else:
            await detect_intro_outro_season.kiq(str(season_id), str(video_id))
    except Exception:
        await redis.delete(key)
        raise


def video_jobs(
    item: MediaItem,
    markers: list[PlayerMarker],
    *,
    source: MediaFile | None = None,
    session_id: str | None = None,
) -> dict[str, Coroutine[Any, Any, Any]]:
    """Return work to await in the importer or supervise on the playback path."""
    jobs: dict[str, Coroutine[Any, Any, Any]] = {}
    if source is not None:
        # Coordinator deduplicates by source cache key, not by session ID.
        jobs["start_trickplay_container"] = start_trickplay_container(
            source.file_path, session_id or f"direct-{source.guid}"
        )
    episode = is_episode_candidate(item)
    if (item.media_type == MediaType.MOVIES or (episode and item.parent_guid)) and (
        missing_video_markers(markers, episode=episode)
    ):
        jobs["video_marker_analysis"] = enqueue_marker_analysis(
            item.guid, season_id=item.parent_guid if episode else None
        )
    return jobs


async def _check_season(db: AsyncSession, season_id: UUID) -> None:
    """Normal imports still trigger the existing season-wide intro comparison."""
    from streamarr.modules.playback.tasks import detect_intro_outro_season

    matches = await db.scalars(
        select(MediaItem.guid)
        .join(MediaFile, MediaFile.media_item_guid == MediaItem.guid)
        .where(
            MediaItem.parent_guid == season_id,
            MediaFile.chromaprint_raw.isnot(None),
        )
        .distinct()
        .limit(2)
    )
    if len(matches.all()) == 2:
        await detect_intro_outro_season.kiq(str(season_id))


async def prepare_imported_video(
    db: AsyncSession, video_id: UUID, *, preload: bool
) -> None:
    """Use the final source after the importer's optional library move."""
    item = await db.get(MediaItem, video_id)
    if not item:
        return
    if item.media_type != MediaType.MOVIES:
        if not is_episode_candidate(item) or not item.parent_guid:
            return
        if item.media_type == MediaType.SHOWS:
            parent = await db.get(MediaItem, item.parent_guid)
            if show_level(item, parent) != EPISODE:
                return
        if not preload:
            await _check_season(db, item.parent_guid)
            return

    source = await local_source(db, video_id) if preload else None
    if preload and not source:
        return

    markers = await MediaMarkerService(db).get_effective_markers(video_id)
    jobs = video_jobs(
        item,
        markers,
        source=source,
        session_id=f"prepare-{source.guid}" if source is not None else None,
    )
    # Each launch has its own resources. Finish both even if a queue is down.
    results = await asyncio.gather(*jobs.values(), return_exceptions=True)
    for name, result in zip(jobs, results, strict=True):
        if isinstance(result, Exception):
            logger.warning(
                "Video preparation %s failed for %s: %s", name, video_id, result
            )
