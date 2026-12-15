"""Use the isolated pytest Redis to exercise actual cross-client contention."""

from uuid import uuid4

import pytest
import redis.asyncio as redis

from streamarr.config import settings
from streamarr.workers.tick_lock import tick_lock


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
