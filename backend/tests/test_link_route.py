from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import Response

from streamarr.api.v1.system import link_route
from streamarr.services import cloud, link_remote


@pytest.mark.asyncio
async def test_link_route_requires_both_user_and_server_access(monkeypatch):
    monkeypatch.setenv("STREAMARR_CLOUD_URL", "https://cloud.example.org")
    monkeypatch.setenv("STREAMARR_LINK_GATEWAY", "gateway:443")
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
