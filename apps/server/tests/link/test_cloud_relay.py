"""Cloud relay policy at the authenticated game-session boundary."""

from unittest.mock import AsyncMock

import httpx
import pytest

from streamarr.modules.link.services import cloud


@pytest.fixture
def linked(tmp_path, monkeypatch):
    monkeypatch.setenv("STREAMARR_CLOUD_URL", "https://cloud.example.org")
    monkeypatch.setenv("STREAMARR_CLOUD_DIR", str(tmp_path))
    monkeypatch.setattr(
        "streamarr.modules.computing.services.credentials.COORDINATOR_JWT_SECRET", "unit-test-key"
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
        assert jwt.get_unverified_claims(token)["scope"] == "coordinator:relay:sid"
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


@pytest.mark.asyncio
async def test_link_replaces_only_private_turn_on_launch_and_reconnect(
    linked, monkeypatch
):
    import json

    lan = [{"urls": ["turn:192.168.1.10:47999"]}]
    public = [{"urls": "turns:relay.example.org:5349"}]

    async def post(_client, url, **kwargs):
        lease = json.loads(kwargs["content"])
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={"ice_servers": [lease] if lease else lan},
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    assert await cloud.game_ice("u", "sid", lan) == lan
    assert await cloud.game_ice("u", "sid", public, via_link=True) == public
    linked.assert_not_called()
    for ice in (lan, None):
        result = await cloud.game_ice("u", "sid", ice, via_link=True)
        assert result == [linked.return_value]
    assert linked.await_count == 2
    cloud.set_relay(cloud.key(), False)
    assert await cloud.game_ice("u", "sid", lan, via_link=True) == []
    assert linked.await_count == 2


@pytest.mark.asyncio
async def test_preflight_hides_lan_and_does_not_mutate_a_game(linked):
    lan = [{"urls": "turn:192.168.1.1:3478", "credential": "private"}]
    result = await cloud.game_ice("u", None, lan, via_link=True)
    assert result == [
        {"urls": "turn:relay.example.org:3478", "username": "u", "credential": "temp"}
    ]
    cloud.set_relay(cloud.key(), False)
    assert await cloud.game_ice("u", None, lan, via_link=True) == []
    linked.assert_awaited_once()


@pytest.mark.asyncio
async def test_preflight_retries_transient_lease_failure(linked):
    linked.side_effect = [httpx.ConnectError("network"), linked.return_value]
    result = await cloud.game_ice("u", None, [], via_link=True)
    assert result[0]["urls"] == "turn:relay.example.org:3478"
    assert linked.await_count == 2


@pytest.mark.asyncio
async def test_link_does_not_send_lan_credentials_on_outage(linked):
    lan = [{"urls": "turn:192.168.1.10:47999", "credential": "private"}]
    stun = [{"urls": "stun:example.org"}]
    linked.side_effect = httpx.ConnectError("offline")
    assert await cloud.game_ice("u", "sid", lan + stun, via_link=True) == stun
    assert linked.await_count == 2


@pytest.mark.asyncio
async def test_link_filters_each_url_without_mutating_local_servers(linked):
    public = "turns:relay.example.org:5349"
    stun = "stun:example.org"
    servers = [
        {"urls": ["turn:192.168.1.10", public], "credential": "shared"},
        {"urls": ["turn:[::1]", stun], "credential": "private"},
        {"urls": "turn:localhost:3478", "credential": "private"},
    ]
    expected = [{"urls": [public], "credential": "shared"}]
    assert await cloud.game_ice("u", None, servers, via_link=True) == expected
    assert await cloud.game_ice("u", "sid", servers, via_link=True) == [
        *expected, {"urls": [stun]}
    ]
    assert servers[0]["urls"][0] == "turn:192.168.1.10"
    linked.assert_not_called()
