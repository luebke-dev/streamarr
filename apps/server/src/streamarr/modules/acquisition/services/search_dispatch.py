"""Dispatch release lookups and coalesce concurrent player requests for a song."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Collection
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from streamarr.infrastructure.cache.redis_client import get_redis
from streamarr.infrastructure.messaging.broker import worker_task
from streamarr.modules.media.models.media import MediaItem

logger = logging.getLogger(__name__)


SEARCH_INTERVAL = timedelta(days=1)


def recent(last: datetime | None) -> bool:
    return (
        last is not None
        and datetime.now(UTC) - (last if last.tzinfo else last.replace(tzinfo=UTC))
        <= SEARCH_INTERVAL
    )


async def enqueue_due(
    db: AsyncSession, guids: Collection[UUID], user_guid: UUID | None = None
) -> int:
    """Share the search window between a scheduled chart and simultaneous players."""
    if not guids:
        return 0
    now = datetime.now(UTC)
    due = await db.scalars(
        select(MediaItem)
        .options(
            load_only(MediaItem.guid, MediaItem.media_type, MediaItem.last_searched_at)
        )
        .where(
            MediaItem.guid.in_(guids),
            or_(
                MediaItem.last_searched_at.is_(None),
                MediaItem.last_searched_at < now - SEARCH_INTERVAL,
            ),
        )
        .order_by(MediaItem.guid)
        .with_for_update()
    )
    queued = 0
    for item in due:
        try:
            if await enqueue(item.guid, user_guid, item.media_type.value):
                item.last_searched_at = now
                queued += 1
        except Exception:
            if user_guid is not None:
                raise
            logger.warning(
                "Cannot enqueue release search for %s", item.guid, exc_info=True
            )
    if queued:
        await db.commit()
    return queued


def _key(guid):
    return "acquisition:song-search:" + str(guid)


async def active(guid) -> bool:
    try:
        async with asyncio.timeout(0.3):
            return bool(await (await get_redis()).exists(_key(guid)))
    except Exception:
        logger.debug("Song search state unavailable", exc_info=True)
        return False


async def finished(guid, ticket: str | None) -> None:
    if not ticket:
        return
    try:
        async with asyncio.timeout(0.3):
            # A late worker cannot clear a newer request for the same recording.
            redis = await get_redis()
            await redis.eval(
                "if redis.call('GET',KEYS[1]) == ARGV[1] then return redis.call('DEL',KEYS[1]) end return 0",
                1,
                _key(guid),
                ticket,
            )
    except Exception:
        logger.debug("Could not clear song search state", exc_info=True)


async def enqueue(guid, user_guid, media_type) -> bool:
    owner = str(user_guid) if user_guid else None
    if media_type != "SONGS":
        await worker_task("search_media_item_releases").kiq(str(guid), owner)
        return True

    ticket: str | None
    ticket = uuid4().hex
    try:
        async with asyncio.timeout(0.3):
            redis = await get_redis()
            # This hint must not outlive a worker crash indefinitely.
            if not await redis.set(_key(guid), ticket, nx=True, ex=90):
                return False
    except Exception:
        logger.debug("Could not reserve song search", exc_info=True)
        ticket = None
    try:
        await worker_task("search_media_item_releases").kiq(
            str(guid), owner, song_ticket=ticket
        )
    except BaseException:
        await finished(guid, ticket)
        raise
    return True
