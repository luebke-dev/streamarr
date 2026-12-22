import asyncio
import logging
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select

from streamarr.infrastructure.cache.redis_client import get_redis
from streamarr.modules.gaming.services import game_push
from streamarr.modules.gaming.services.lightrays import owned_sessions
from streamarr.modules.media.models.media import MediaItem, MediaType
from streamarr.modules.media.services.media_access import max_age_for_user
from streamarr.modules.users.models.user import User
from streamarr.shared.age_rating import age_filter_clause

logger = logging.getLogger(__name__)


async def personal_session_cards(
    current_user, permissions, session, previews: bool = False
):
    """Gate the personal session list equally for the app and remote assistants."""
    if not permissions or permissions.max_game_streams <= 0:
        return []
    return await session_cards(str(current_user.guid), session, previews)


async def session_cards(owner: str, session, previews: bool):
    try:
        items, _ = await owned_sessions(owner, previews=previews)
        if not items:
            return []
        # A user's age limit can change while a game is parked. Recheck before
        # returning previews or issuing live preview tickets (including push).
        user = await session.get(User, UUID(owner))
        if user is None:
            return []
        limit = max_age_for_user(user)
        if limit is not None:
            permitted = await session.scalars(
                select(MediaItem.guid).where(
                    MediaItem.guid.in_([UUID(item["media_id"]) for item in items]),
                    MediaItem.media_type == MediaType.GAMES,
                    age_filter_clause(limit),
                )
            )
            allowed = {str(guid) for guid in permitted}
            items = [item for item in items if item["media_id"] in allowed]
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
