"""Cloud relay policy at the authenticated game-session boundary."""

from unittest.mock import AsyncMock

import httpx
import pytest

from streamarr.services import cloud


@pytest.fixture
def linked(tmp_path, monkeypatch):
    monkeypatch.setenv("STREAMARR_CLOUD_URL", "https://cloud.example.org")
    monkeypatch.setenv("STREAMARR_CLOUD_DIR", str(tmp_path))
    monkeypatch.setattr(
        "streamarr.services.lightrays.LIGHTRAYS_JWT_SECRET", "unit-test-key"
    )
    private = cloud.key(create=True)
    cloud.set_relay(private, True)
    request = AsyncMock(
        return_value={
            "urls": "turn:relay.example.org:3478",
            "credential": "temp",
            "username": "u",
            "expires_at": 123,
        }
    )
    monkeypatch.setattr(cloud, "request", request)
    return request


@pytest.mark.asyncio
async def test_local_turn_and_opt_out_never_request_credentials(linked):
    own = [{"urls": ["turns:local.example.org:5349"]}]
    assert await cloud.game_ice("u", "sid", own) == own
    cloud.set_relay(cloud.key(), False)
    assert await cloud.game_ice("u", "sid", []) == []
    linked.assert_not_called()


@pytest.mark.asyncio
async def test_reconnect_checks_actual_relay_first(linked, monkeypatch):
    own = [{"urls": "turn:local.example.org:3478"}]

    async def post(_client, url, **kwargs):
        assert kwargs["content"] == "null"
        return httpx.Response(
            200, request=httpx.Request("POST", url), json={"ice_servers": own}
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    assert await cloud.game_ice("u", "sid", None) == own
    linked.assert_not_called()


@pytest.mark.asyncio
async def test_only_release_lease_to_client_after_session_accepts(linked, monkeypatch):
    import json

    from jose import jwt

    stun = [{"urls": "stun:example.org"}]

    async def post(_client, url, **kwargs):
        token = kwargs["headers"]["Authorization"].split()[1]
        assert jwt.get_unverified_claims(token)["scope"] == "lightrays:relay:sid"
        assert json.loads(kwargs["content"]) == linked.return_value
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={"ice_servers": [*stun, linked.return_value]},
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    assert await cloud.game_ice("u", "sid", stun) == [*stun, linked.return_value]
    linked.side_effect = httpx.ConnectError("offline")
    assert await cloud.game_ice("u", "sid", stun) == stun
