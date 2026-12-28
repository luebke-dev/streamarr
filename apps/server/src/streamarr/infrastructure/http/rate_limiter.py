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
local amount = tonumber(ARGV[5])
for i = 6, #ARGV, 2 do
    local used = redis.call('ZCOUNT', KEYS[1], '(' .. ARGV[i], '+inf')
    if used + amount > tonumber(ARGV[i + 1]) then return 0 end
end
for i = 1, amount do
    redis.call('ZADD', KEYS[1], ARGV[2], ARGV[3] .. ':' .. i)
end
redis.call('EXPIRE', KEYS[1], ARGV[4])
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
    *,
    additional: tuple[tuple[int, int], ...] = (),
    amount: int = 1,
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
    windows = ((limit, period_minutes), *additional)
    if amount < 1:
        return False
    longest = max(minutes for _, minutes in windows) * 60
    bounds = [
        value for count, minutes in windows for value in (now - minutes * 60, count)
    ]

    accepted = await r.eval(
        _SLIDING,
        1,
        key,
        now - longest,
        now,
        str(uuid.uuid4()),
        longest + 60,
        amount,
        *bounds,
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


async def check_permission_limit(
    user_id: uuid.UUID, action: str, permissions, *, amount: int = 1
) -> bool:
    """Reserve actions once, atomically checking every applicable period."""
    return await check_and_record(
        user_id,
        action,
        getattr(permissions, action + "_limit"),
        getattr(permissions, action + "_period_minutes"),
        additional=tuple(
            getattr(permissions, "additional_rate_limits", {}).get(action, ())
        ),
        amount=amount,
    )
