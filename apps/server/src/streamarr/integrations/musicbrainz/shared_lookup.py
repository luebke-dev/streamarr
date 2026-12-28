"""Join identical in-flight MusicBrainz lookups across API and worker processes."""

import asyncio
import json
from collections.abc import Awaitable, Callable

from redis.exceptions import RedisError

from streamarr.infrastructure.cache.redis_client import get_redis
from streamarr.infrastructure.messaging.tick_lock import tick_lock

# Store public metadata just long enough for concurrent callers to collect it.
# The existing local CatalogCache owns the normal TTL and memory budget.
_REPLY_LIMIT = 1024 * 1024


async def shared_lookup(
    key: bytes, request: Callable[[], Awaitable[dict | None]]
) -> dict | None:
    pending = "metadata:musicbrainz:pending:" + key.hex()
    response = "metadata:musicbrainz:response:" + key.hex()
    try:
        redis = await get_redis()
        async with (
            asyncio.timeout(55),
            tick_lock(pending, ttl=60, client=redis, raise_on_error=True) as acquired,
        ):
            if acquired:
                # A subsequent explicit refresh may return nothing or be cancelled.
                # Never let a waiting process reuse a previous flight's reply.
                await redis.delete(response)
                result = await request()
                if result is not None:
                    encoded = json.dumps(
                        result, separators=(",", ":"), ensure_ascii=False
                    )
                    if len(encoded.encode()) <= _REPLY_LIMIT:
                        try:
                            await redis.set(response, encoded, ex=10)
                        except (RedisError, OSError):
                            pass  # The requester already has a valid response.
                return result
            async with asyncio.timeout(7):
                # The lease belongs to another process. Check promptly for
                # fast replies, then back off to two checks per second.
                delay = 0.05
                while await redis.exists(pending):
                    await asyncio.sleep(delay)
                    delay = min(0.5, delay * 2)
                raw = await redis.get(response)
                if raw:
                    doc = json.loads(raw)
                    if isinstance(doc, dict):
                        return doc
    except (TimeoutError, RedisError, OSError, ValueError, RecursionError):
        # The API and workers cannot independently spend the same IP budget.
        # Serve local data or defer this job until coordination is available.
        return None
    return None
