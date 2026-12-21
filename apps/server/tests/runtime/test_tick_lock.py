"""Use the isolated pytest Redis to exercise actual cross-client contention."""

import asyncio
from uuid import uuid4

import pytest
import redis.asyncio as redis
from redis.exceptions import LockNotOwnedError

from streamarr.core.config import settings
from streamarr.infrastructure.messaging.tick_lock import tick_lock


@pytest.mark.asyncio
async def test_job_failure_releases_lease_and_preserves_exception():
    key = f"tick:{uuid4()}"
    with pytest.raises(RuntimeError, match="worker failure"):
        async with tick_lock(key) as first:
            assert first
            async with tick_lock(key) as other:
                assert not other
            raise RuntimeError("worker failure")
    async with tick_lock(key) as retry:
        assert retry


@pytest.mark.asyncio
async def test_expired_holder_cannot_unlock_successor():
    key = f"tick:{uuid4()}"
    async with redis.from_url(settings.redis_url) as client:
        async with tick_lock(key) as first:
            assert first
            await client.set(key, "successor", ex=30)
        assert await client.get(key) == b"successor"


@pytest.mark.asyncio
async def test_redis_outage_skips_ticks_but_propagates_for_retry(monkeypatch):
    def offline(*_args, **_kwargs):
        raise ConnectionError("offline")

    monkeypatch.setattr(redis, "from_url", offline)
    async with tick_lock("scheduled") as acquired:
        assert not acquired
    with pytest.raises(ConnectionError, match="offline"):
        async with tick_lock("event", raise_on_error=True):
            pytest.fail("No work without a lease")


@pytest.mark.asyncio
async def test_long_operation_renews_a_short_lease_without_closing_borrowed_pool():
    key = f"tick:{uuid4()}"
    async with redis.from_url(settings.redis_url, decode_responses=True) as pool:
        async with tick_lock(key, ttl=1, client=pool, renew=True) as acquired:
            assert acquired
            await asyncio.sleep(1.2)
            async with tick_lock(key) as other:
                assert not other
        assert await pool.exists(key) == 0
        async with tick_lock(key) as next_worker:
            assert next_worker


@pytest.mark.asyncio
async def test_renewal_loss_cancels_work_without_touching_successor():
    key = f"tick:{uuid4()}"
    async with redis.from_url(settings.redis_url) as pool:
        async with asyncio.timeout(3):
            with pytest.raises(ExceptionGroup) as error:
                async with tick_lock(key, ttl=1, client=pool, renew=True) as acquired:
                    assert acquired
                    await pool.set(key, "successor", ex=30)
                    await asyncio.Event().wait()
        assert isinstance(error.value.exceptions[0], LockNotOwnedError)
        assert await pool.get(key) == b"successor"
