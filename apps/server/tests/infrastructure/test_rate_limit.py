"""Rate limiter behavior tests."""

import asyncio
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import HTTPException
from redis.exceptions import ConnectionError as RedisConnectionError
from starlette.requests import Request

from streamarr.api.rate_limit import rate_limit
from streamarr.infrastructure.http import rate_limiter


def _request() -> Request:
    return Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/",
            "headers": [],
            "client": ("127.0.0.1", 12345),
        }
    )


async def test_rate_limiter_fails_closed_when_redis_is_unavailable(monkeypatch):
    monkeypatch.setattr(
        rate_limiter,
        "get_redis",
        AsyncMock(side_effect=RedisConnectionError("redis down")),
    )
    dependency = rate_limit(max_calls=1, window_seconds=60, scope="auth")
    with pytest.raises(HTTPException) as exc:
        await dependency(_request())
    assert exc.value.status_code == 503


async def test_rate_limiter_rejects_calls_above_limit():
    dependency = rate_limit(max_calls=1, window_seconds=60, scope="auth")
    await dependency(_request())
    with pytest.raises(HTTPException) as exc:
        await dependency(_request())
    assert exc.value.status_code == 429
    assert 0 < int(exc.value.headers["Retry-After"]) <= 60


async def test_rate_limiter_sets_expiry_and_preserves_window():
    redis = await rate_limiter.get_redis()
    key = "streamarr:ratelimit:auth:127.0.0.1"
    dependency = rate_limit(max_calls=3, window_seconds=60, scope="auth")
    await dependency(_request())
    assert 0 < await redis.ttl(key) <= 60
    await redis.expire(key, 30)
    await dependency(_request())
    assert 0 < await redis.ttl(key) <= 30
    await redis.persist(key)
    await dependency(_request())
    assert 0 < await redis.ttl(key) <= 60


async def test_parallel_actions_respect_the_sliding_limit():
    user = uuid4()
    results = await asyncio.gather(
        *(rate_limiter.check_and_record(user, "play", 3, 5) for _ in range(12))
    )
    assert sum(results) == 3


async def test_multiple_sliding_limits_use_one_history_and_atomic_batch(monkeypatch):
    from time import time
    from types import SimpleNamespace

    user = uuid4()
    now = time()
    monkeypatch.setattr(rate_limiter, "time", SimpleNamespace(time=lambda: now))
    permissions = SimpleNamespace(
        playback_limit=3,
        playback_period_minutes=1440,
        additional_rate_limits={"playback": [(2, 60)]},
    )

    async def consume(amount=1):
        return await rate_limiter.check_permission_limit(
            user, "playback", permissions, amount=amount
        )

    assert await consume()
    assert not await consume(2)
    assert sum(await asyncio.gather(*(consume() for _ in range(8)))) == 1
    now += 3600
    assert await consume()
    assert not await consume()
    now += 3600
    assert not await consume()
    now += 22 * 3600
    assert await consume(2)
    assert not await consume()
