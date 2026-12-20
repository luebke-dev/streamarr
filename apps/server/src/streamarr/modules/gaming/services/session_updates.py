import asyncio
import logging

from fastapi import (
    HTTPException,
)

from streamarr.infrastructure.cache.redis_client import get_redis
from streamarr.modules.gaming.services import game_push
from streamarr.modules.gaming.services.lightrays import owned_sessions

logger = logging.getLogger(__name__)


async def session_cards(owner: str, session, previews: bool):
    try:
        items, _ = await owned_sessions(owner, previews=previews)
        if items:
            settings = await game_push.inactivity_settings(session)
            for item in items:
                item["inactivity_minutes"] = settings.minutes if settings.enabled else 0
        return items
    except Exception as exc:
        raise HTTPException(
            status_code=503, detail="Game sessions unavailable"
        ) from exc


async def queue_sync(owner: str):
    """The game launch and stop paths never wait for the bridge or Lightrays polling."""
    try:
        async with asyncio.timeout(1):
            redis = await get_redis()
            if await redis.zscore(game_push.OWNERS, owner):
                from streamarr.modules.gaming.jobs.game_push import sync_game_push

                await sync_game_push.kiq(owner)
    except Exception:
        logger.warning("Android game updates deferred to scheduled reconciliation")
