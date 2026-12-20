"""Shared recommendation rebuilds for scheduled and user-triggered tasks."""

import asyncio
import logging
from itertools import batched
from uuid import UUID

from redis.exceptions import RedisError
from sqlalchemy import select

from streamarr.core.database import sessionmanager
from streamarr.infrastructure.cache.redis_client import get_redis
from streamarr.infrastructure.messaging.task_events import record_worker_task_event
from streamarr.modules.recommendations.services.recommendation import (
    RecommendationService,
)
from streamarr.modules.users.models.user import User

logger = logging.getLogger(__name__)


async def _rebuild_one(guid: UUID, kind: str, profiles: bool, lists: bool) -> None:
    async with sessionmanager.session() as db:
        service = RecommendationService(db)
        try:
            if profiles:
                await service.build_user_profile(str(guid), kind)
            if lists:
                await service.rebuild_for_you_list(guid, kind)
                await service.rebuild_top_picks_list(guid, kind)
                await service.rebuild_because_you_watched_lists(guid, kind)
                await service.rebuild_friends_watching_list(guid, kind)
        finally:
            await service.close()


async def _debounced(guid: str) -> bool:
    try:
        redis = await get_redis()
        return not await redis.set(f"recs:debounce:{guid}", "1", ex=300, nx=True)
    except RedisError:
        logger.warning("Recommendation debounce unavailable")
        return False


async def rebuild(
    task_id: str, *, profiles: bool, lists: bool, user_guid: str | None = None
) -> None:
    if user_guid and await _debounced(user_guid):
        return
    event = {"task_id": task_id, "category": "recommendations"}
    run_id = await record_worker_task_event(
        **event, status="queued", message=f"Queued {task_id}"
    )
    failures = 0
    try:
        if user_guid:
            users = [UUID(user_guid)]
        else:
            async with sessionmanager.session() as db:
                users = list(
                    (
                        await db.scalars(
                            select(User.guid).where(User.is_active.is_(True))
                        )
                    ).all()
                )

        # Limit sessions and queued coroutine objects even on large installations.
        jobs = ((guid, kind) for guid in users for kind in ("MOVIES", "SHOWS"))

        limit = 1 if user_guid else (5 if lists else 10)
        for group in batched(jobs, limit, strict=False):
            results = await asyncio.gather(
                *(_rebuild_one(guid, kind, profiles, lists) for guid, kind in group),
                return_exceptions=True,
            )
            for result in results:
                if isinstance(result, BaseException):
                    if not isinstance(result, Exception):
                        raise result
                    failures += 1
                    logger.warning(
                        "Recommendation rebuild failed (%s)", type(result).__name__
                    )
    except Exception as exc:
        await record_worker_task_event(
            **event,
            status="failed",
            run_id=run_id,
            message=f"Failed {task_id}",
            error=type(exc).__name__,
        )
        raise
    await record_worker_task_event(
        **event,
        status="failed" if failures else "completed",
        run_id=run_id,
        message=f"{task_id} finished with {failures} failures",
    )
