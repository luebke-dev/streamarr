"""Non-blocking leases shared by scheduled jobs across worker processes."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import redis.asyncio as redis_async

from streamarr.core.config import settings

logger = logging.getLogger(__name__)


@asynccontextmanager
async def tick_lock(
    key: str, ttl: int = 50, *, raise_on_error: bool = False
) -> AsyncIterator[bool]:
    """Skip contention. One-off tasks can propagate acquisition errors for broker retry."""
    client = None
    try:
        try:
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
            yield True
        finally:
            try:
                # redis-py compares the owner token atomically on release.
                await lock.release()
            except Exception:
                logger.warning("Unable to release %s", key, exc_info=True)
    finally:
        if client is not None:
            try:
                await client.aclose()
            except Exception:
                logger.warning("Unable to close Redis client for %s", key, exc_info=True)
