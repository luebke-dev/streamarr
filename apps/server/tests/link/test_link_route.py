from types import SimpleNamespace
from unittest.mock import ANY, AsyncMock

import pytest
from fastapi import HTTPException, Request, Response

from streamarr.modules.admin.routes.system import link_route
from streamarr.modules.link.services import cloud, link_remote


def local_request():
    return Request({"type": "http", "client": ("127.0.0.1", 443), "headers": []})


@pytest.mark.parametrize("action", ["enable", "remote-enable"])
async def test_exhausted_base_plan_keeps_link_but_cannot_enable_relay(
    monkeypatch, tmp_path, action
):
    from streamarr.modules.link.routes.cloud import Command, change, status

    monkeypatch.setenv("STREAMARR_CLOUD_DIR", str(tmp_path))
    private = cloud.key(create=True)
    record = {
        "connected": True,
        "plan": "base",
        "relay_allowed": False,
        "limit_bytes": 50_000_000_000,
        "used_bytes": 50_000_000_000,
        "backups": False,
    }
    monkeypatch.setattr(cloud, "request", AsyncMock(return_value=record))
    state = await status(None, Response(), local_request())
    assert all(state[field] == value for field, value in record.items())
    with pytest.raises(HTTPException) as exc:
        await change(Command(action=action), None, Response(), local_request())
    assert exc.value.status_code == 409
    assert not cloud.relay_enabled(private)
    assert not link_remote.enabled(private)


@pytest.mark.parametrize("value", [None, "", "   "])
async def test_default_link_address_does_not_contact_service_before_start(
    monkeypatch, tmp_path, value
):
    from streamarr.modules.link.routes.cloud import Command, change, status

    if value is None:
        monkeypatch.delenv("STREAMARR_CLOUD_URL", raising=False)
    else:
        monkeypatch.setenv("STREAMARR_CLOUD_URL", value)
    monkeypatch.setenv("STREAMARR_CLOUD_DIR", str(tmp_path))
    remote = AsyncMock(return_value={"connected": False})
    monkeypatch.setattr(cloud, "request", remote)
    response = Response()
    result = await status(None, response, local_request())
    assert result == {
        "configured": True,
        "connected": False,
        "endpoint": "https://api.streamarr.luebke.dev",
        "account_url": "https://account.streamarr.luebke.dev/",
    }
    assert "no-store" in response.headers["Cache-Control"]
    remote.assert_not_awaited()
    assert not list(tmp_path.iterdir())
    result = await change(Command(action="start"), None, response, local_request())
    assert result["url"].startswith("https://account.streamarr.luebke.dev/connect?key=")
    assert not any(
        result.get(key) for key in ["connected", "relay", "daily", "remote_enabled"]
    )
    remote.assert_awaited_once_with(ANY, "status", "")
    assert cloud.fingerprint(cloud.key()) == result["fingerprint"]


def test_link_preserves_custom_https_origin(monkeypatch):
    monkeypatch.setenv("STREAMARR_CLOUD_URL", " https://link.example.org:8443/ ")
    assert cloud.origin() == "https://link.example.org:8443"
    assert cloud.account_url(cloud.origin()) == "https://link.example.org:8443/account"
    assert (
        cloud.account_url(cloud.origin(), "connect")
        == "https://link.example.org:8443/connect"
    )


@pytest.mark.parametrize(
    ("endpoint", "portal"),
    [
        ("https://api.streamarr.luebke.dev", "https://account.streamarr.luebke.dev"),
        ("https://private.example.org", "https://private.example.org"),
    ],
)
async def test_connected_server_browser_links(monkeypatch, tmp_path, endpoint, portal):
    from streamarr.modules.link.routes.cloud import status

    monkeypatch.setenv("STREAMARR_CLOUD_URL", endpoint)
    monkeypatch.setenv("STREAMARR_CLOUD_DIR", str(tmp_path))
    cloud.key(create=True)
    monkeypatch.setattr(
        cloud, "request", AsyncMock(return_value={"connected": True, "billing": True})
    )
    result = await status(None, Response(), local_request())
    assert result["endpoint"] == endpoint
    assert result["account_url"] == (
        portal + "/account" if endpoint == portal else portal + "/"
    )
    assert result["billing_url"] == portal + "/billing"


@pytest.mark.asyncio
async def test_link_route_requires_both_user_and_server_access(monkeypatch):
    monkeypatch.setenv("STREAMARR_CLOUD_URL", "https://cloud.example.org")
    monkeypatch.delenv("STREAMARR_LINK_GATEWAY", raising=False)
    monkeypatch.setattr(cloud, "key", lambda: object())
    monkeypatch.setattr(
        link_remote, "enabled", lambda _: {"host": "assigned.example.org"}
    )
    allowed = AsyncMock(return_value=True)
    monkeypatch.setattr(link_remote, "allowed", allowed)
    response = Response()
    user = SimpleNamespace(is_superuser=False)
    permissions = SimpleNamespace(remote_access_enabled=False)
    assert await link_route(response, user, permissions) == {"url": None}
    permissions.remote_access_enabled = True
    assert await link_route(response, user, permissions) == {
        "url": "https://assigned.example.org"
    }
    assert "no-store" in response.headers["Cache-Control"]
    allowed.return_value = False
    assert await link_route(response, user, permissions) == {"url": None}


@pytest.mark.parametrize("value", [None, "", "   "])
def test_link_gateway_defaults_to_compose_service(monkeypatch, value):
    if value is None:
        monkeypatch.delenv("STREAMARR_LINK_GATEWAY", raising=False)
    else:
        monkeypatch.setenv("STREAMARR_LINK_GATEWAY", value)
    assert link_remote.address(link_remote.gateway()) == ("link-gateway", 443)


def test_link_gateway_override(monkeypatch):
    monkeypatch.setenv("STREAMARR_LINK_GATEWAY", " custom-gateway:8443 ")
    assert link_remote.address(link_remote.gateway()) == ("custom-gateway", 8443)


@pytest.mark.parametrize("value", ["missing-port", "custom-gateway:0", "bad:port"])
def test_invalid_gateway_does_not_fall_back(monkeypatch, value):
    monkeypatch.setenv("STREAMARR_LINK_GATEWAY", value)
    assert not link_remote.gateway_configured()
