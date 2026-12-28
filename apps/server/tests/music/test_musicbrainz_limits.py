"""Exercise the API/worker request budget with a fake upstream and the test Redis."""

import asyncio
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from unittest.mock import AsyncMock

import httpx
import pytest
from redis.exceptions import RedisError

from streamarr.integrations.musicbrainz import provider, shared_lookup


@pytest.fixture(autouse=True)
def fresh_catalog(monkeypatch):
    monkeypatch.setattr(provider, "_response_cache", provider.CatalogCache())
    monkeypatch.setattr(provider, "_next_request_time", 0.0)


async def test_workers_share_one_request_and_each_get_a_private_copy():
    calls = []

    async def remote(request):
        calls.append(request)
        await asyncio.sleep(0.2)
        return httpx.Response(200, json={"artists": [{"name": "Sample"}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(remote)) as http:
        clients = [provider.MusicBrainz(client=http) for _ in range(6)]
        results = await asyncio.gather(
            *(
                client._request("artist", {"query": "Example"}, refresh=True)
                for client in clients
            )
        )
        assert len(calls) == 1
        assert provider.app_version() in calls[0].headers["User-Agent"]
        assert (
            "https://github.com/luebke-dev/streamarr" in calls[0].headers["User-Agent"]
        )
        results[0]["artists"].clear()
        assert all(result["artists"] == [{"name": "Sample"}] for result in results[1:])
        cache = await clients[0]._request("artist", {"query": "Example"})
        assert cache["artists"] and len(calls) == 1


@pytest.mark.parametrize("layer", [provider, shared_lookup])
async def test_lost_coordination_never_falls_back_to_unregulated_queries(
    layer, monkeypatch
):
    monkeypatch.setattr(
        layer, "get_redis", AsyncMock(side_effect=RedisError("offline"))
    )
    http = AsyncMock()
    api = provider.MusicBrainz(client=http)
    key = provider._response_cache.key("release", None)
    provider._response_cache.put(key, {"id": "known"})
    assert await api._request("release") == {"id": "known"}
    assert await api._request("release", refresh=True) == {}
    with pytest.raises(ConnectionError):
        await api._request("recording", require_response=True)
    http.get.assert_not_awaited()


async def test_failed_or_cancelled_leader_never_replays_previous_reply():
    key = provider.CatalogCache.key("recording", {"query": "fixture"})
    started = asyncio.Event()
    release = asyncio.Event()

    async def remote():
        started.set()
        await release.wait()

    last = AsyncMock(return_value={"recordings": [{"title": "old"}]})
    assert await shared_lookup.shared_lookup(key, last)
    first = asyncio.create_task(shared_lookup.shared_lookup(key, remote))
    await asyncio.wait_for(started.wait(), timeout=2)
    waiting = asyncio.create_task(shared_lookup.shared_lookup(key, last))
    await asyncio.sleep(0.1)
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    assert await waiting is None
    last.assert_awaited_once()
    assert await shared_lookup.shared_lookup(key, last)


async def test_shared_backoff_understands_http_date_and_never_shortens_a_pause():
    stamp = format_datetime(datetime.now(UTC) + timedelta(seconds=150), usegmt=True)
    assert not await provider._defer_requests(stamp, 0)
    await provider._defer_requests("1", 0)
    redis = await provider.get_redis()
    assert 135 <= await redis.ttl(provider._RATE_KEY) <= 151
    assert not await provider._reserve_request()
