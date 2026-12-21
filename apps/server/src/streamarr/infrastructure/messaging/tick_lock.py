"""Non-blocking leases shared by scheduled jobs across worker processes."""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, nullcontext

import redis.asyncio as redis_async
from redis.asyncio.lock import Lock

from streamarr.core.config import settings

logger = logging.getLogger(__name__)


@asynccontextmanager
async def _renewing(lock: Lock, ttl: int) -> AsyncIterator[None]:
    """Keep long operations exclusive with a short failover window on worker loss."""

    async def renew() -> None:
        while True:
            await asyncio.sleep(ttl / 3)
            # Atomic and owner-checked. On loss, the group cancels the work.
            await lock.reacquire()

    async with asyncio.TaskGroup() as group:
        heartbeat = group.create_task(renew())
        try:
            yield
        finally:
            heartbeat.cancel()


@asynccontextmanager
async def tick_lock(
    key: str,
    ttl: int = 50,
    *,
    raise_on_error: bool = False,
    client: redis_async.Redis | None = None,
    renew: bool = False,
) -> AsyncIterator[bool]:
    """Skip contention. A caller-supplied pool stays open after releasing the lease."""
    own_client = client is None
    try:
        try:
            if client is None:
                client = redis_async.from_url(settings.redis_url)
            lock = client.lock(key, timeout=ttl, blocking=False)
            acquired = await lock.acquire()
        except Exception:
            logger.warning("Unable to acquire %s", key, exc_info=True)
            if raise_on_error:
                raise
            acquired = False
        if not acquired:
            yield False
            return
        try:
            async with _renewing(lock, ttl) if renew else nullcontext():
                yield True
        finally:
            try:
                # redis-py compares the owner token atomically on release.
                await lock.release()
            except Exception:
                logger.warning("Unable to release %s", key, exc_info=True)
    finally:
        if own_client and client is not None:
            try:
                await client.aclose()
            except Exception:
                logger.warning(
                    "Unable to close Redis client for %s", key, exc_info=True
                )
