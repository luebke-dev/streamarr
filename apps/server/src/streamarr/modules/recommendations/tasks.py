import logging

from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from streamarr.core.database import sessionmanager
from streamarr.infrastructure.messaging.broker import broker

# Unified media models
from streamarr.modules.media.models.media import (
    MediaItem,
)

logger = logging.getLogger(__name__)


@broker.task(
    task_name="streamarr.worker:rebuild_user_profiles", schedule=[{"cron": "0 4 * * *"}]
)
async def rebuild_user_profiles() -> None:
    from streamarr.modules.recommendations.jobs.recommendations import rebuild

    await rebuild("rebuild_user_profiles", profiles=True, lists=False)


@broker.task(
    task_name="streamarr.worker:refresh_recommendation_lists",
    schedule=[{"cron": "30 4 * * *"}],
)
async def refresh_recommendation_lists() -> None:
    from streamarr.modules.recommendations.jobs.recommendations import rebuild

    await rebuild("refresh_recommendation_lists", profiles=False, lists=True)


@broker.task(
    task_name="streamarr.worker:refresh_release_radars",
    schedule=[{"cron": "0 6 * * *"}],
)
async def refresh_release_radars() -> None:
    """Friday release selections, with daily catch-up after missed jobs and outages."""
    from streamarr.modules.recommendations.jobs.release_radar import refresh_radars

    await refresh_radars()


@broker.task(task_name="streamarr.worker:rebuild_user_recommendations")
async def rebuild_user_recommendations(user_guid: str) -> None:
    from streamarr.modules.recommendations.jobs.recommendations import rebuild

    await rebuild(
        "rebuild_user_recommendations", profiles=True, lists=True, user_guid=user_guid
    )


@broker.task(
    task_name="streamarr.worker:warm_external_similarity_cache",
    schedule=[{"cron": "0 */12 * * *"}],
)  # Every 12h
async def warm_external_similarity_cache() -> None:
    """Pre-warm the TMDB similar/recommendations Redis cache for the top
    ~500 most-viewed owned movies + shows."""

    async def _run() -> None:
        from streamarr.modules.playback.models.viewing_history import ViewingHistory
        from streamarr.modules.recommendations.services.recommendation import (
            RecommendationService,
        )

        async with sessionmanager.session() as db:
            top = await db.execute(
                select(MediaItem, func.count().label("views"))
                .join(ViewingHistory, ViewingHistory.media_item_guid == MediaItem.guid)
                .where(MediaItem.media_type.in_(("MOVIES", "SHOWS")))
                .group_by(MediaItem.guid)
                .order_by(func.count().desc())
                .options(selectinload(MediaItem.external_ids))
                .limit(500)
            )
            items = [row[0] for row in top.all()]
            svc = RecommendationService(db)
            for item in items:
                tmdb_id = await svc._provider_id_of(item, "tmdb")
                if not tmdb_id:
                    continue
                mt = item.media_type.value
                segment = {"MOVIES": "movie", "SHOWS": "tv"}.get(mt)
                if not segment:
                    continue
                try:
                    await svc.tmdb_similar_cached(tmdb_id, segment)
                except Exception as e:
                    logger.debug("warm cache failed for %s: %s", tmdb_id, e)
            await svc.close()

    await _run()
