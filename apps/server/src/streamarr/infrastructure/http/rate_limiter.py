"""Redis-based rate limiter for permission enforcement."""

import logging
import time
import uuid

from streamarr.infrastructure.cache.redis_client import get_redis

logger = logging.getLogger(__name__)

# Keep the fixed-window counter and its expiry in a single operation. Repair
# counters left without a TTL when a worker stopped between INCR and EXPIRE.
_FIXED = """
local count = redis.call('INCR', KEYS[1])
local ttl = redis.call('TTL', KEYS[1])
if ttl < 0 then
    redis.call('EXPIRE', KEYS[1], ARGV[1])
    ttl = tonumber(ARGV[1])
end
return {count, ttl}
"""

_SLIDING = """
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', ARGV[1])
if redis.call('ZCARD', KEYS[1]) >= tonumber(ARGV[2]) then return 0 end
redis.call('ZADD', KEYS[1], ARGV[3], ARGV[4])
redis.call('EXPIRE', KEYS[1], ARGV[5])
return 1
"""


async def count_request(
    scope: str, client: str, window_seconds: int
) -> tuple[int, int]:
    redis = await get_redis()
    count, ttl = await redis.eval(
        _FIXED, 1, f"streamarr:ratelimit:{scope}:{client}", window_seconds
    )
    return count, ttl


async def check_and_record(
    user_id: uuid.UUID,
    action: str,
    limit: int | None,
    period_minutes: int,
) -> bool:
    """
    Atomically check rate limit and record the action if allowed.

    Returns True if the action was allowed and recorded, False if rate limit exceeded.
    """
    if limit is None:
        return True

    r = await get_redis()
    key = f"streamarr:ratelimit:{user_id}:{action}"
    now = time.time()
    window_start = now - (period_minutes * 60)

    accepted = await r.eval(
        _SLIDING,
        1,
        key,
        window_start,
        limit,
        now,
        str(uuid.uuid4()),
        int(period_minutes * 60) + 60,
    )
    if not accepted:
        logger.warning(
            "Rate limit exceeded: user_id=%s action=%s limit=%d period=%dm",
            user_id,
            action,
            limit,
            period_minutes,
        )
    return bool(accepted)
