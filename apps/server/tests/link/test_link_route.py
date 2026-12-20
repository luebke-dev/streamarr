from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import Response

from streamarr.modules.admin.routes.system import link_route
from streamarr.modules.link.services import cloud, link_remote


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
