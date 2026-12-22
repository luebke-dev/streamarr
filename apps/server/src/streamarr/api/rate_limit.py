"""Redis-backed rate limiter for abuse-sensitive endpoints.

Uses a fixed-window counter per (key, window_seconds). Keys survive a worker
restart and are shared across backend replicas because they live in Redis.
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from fastapi import HTTPException, Request, status
from redis.exceptions import RedisError

from streamarr.infrastructure.http.client_ip import real_client_ip
from streamarr.infrastructure.http.rate_limiter import count_request

logger = logging.getLogger(__name__)


def _default_key(request: Request) -> str:
    return real_client_ip(request) or "unknown"


def rate_limit(
    *,
    max_calls: int,
    window_seconds: int,
    scope: str,
    key_fn: Callable[[Request], str] | None = None,
):
    """Return a FastAPI dependency that enforces a per-client rate limit.

    Args:
        max_calls: allowed calls within ``window_seconds``.
        window_seconds: fixed-window length in seconds.
        scope: logical name used as a Redis-key prefix so different endpoints
            don't share counters.
        key_fn: resolves the per-client key (defaults to IP-based).
    """

    resolver = key_fn or _default_key

    async def dependency(request: Request) -> None:
        try:
            count, retry_after = await count_request(
                scope, resolver(request), window_seconds
            )
        except RedisError as e:
            logger.warning("Rate limiter unavailable for scope %s: %s", scope, e)
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Rate limiter unavailable",
            ) from e

        if count > max_calls:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Rate limit exceeded for {scope}",
                headers={"Retry-After": str(max(retry_after, 1))},
            )

    return dependency


# The HTTP API and MCP share one bucket for joining a watch party.
join_rate_limit = rate_limit(max_calls=10, window_seconds=60, scope="party-join")
