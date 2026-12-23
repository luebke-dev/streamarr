"""Use the production administrator dependency behind the Link gateway."""

import json
from unittest.mock import AsyncMock

import pytest
from starlette.requests import Request

from streamarr.modules.auth.security.dependencies import can_manage_link_administration
from streamarr.modules.link.services import cloud, link_remote

REMOTE = {"X-Streamarr-Remote": "1"}
DASHBOARD = (
    "sessions/active",
    "downloads/overview",
    "users/online",
    "settings/dashboard",
    "system/monitor",
)


@pytest.fixture
def tunnel(monkeypatch, tmp_path):
    monkeypatch.setenv("STREAMARR_CLOUD_DIR", str(tmp_path))
    monkeypatch.setenv("STREAMARR_CLOUD_URL", "https://cloud.example.org")
    key = cloud.key(create=True)
    config = {"origin": cloud.origin(), "host": "media.example.org", "edges": []}
    link_remote.config(key).write_text(json.dumps(config))
    monkeypatch.setattr(link_remote, "allowed", AsyncMock(return_value=True))
    monkeypatch.setattr(
        cloud, "request", AsyncMock(return_value={"connected": True, "remote": config})
    )
    return key


async def test_remote_admin_requires_local_consent(
    client, tunnel, admin_headers, user_headers, monkeypatch
):
    monkeypatch.setattr(
        "streamarr.modules.admin.services.system_monitor.monitor_snapshot",
        AsyncMock(return_value={"history": []}),
    )
    monkeypatch.setattr(
        "streamarr.modules.downloads.services.download_control.DownloadControlService.overview",
        AsyncMock(return_value={"jobs": []}),
    )
    admin = {**admin_headers, **REMOTE}
    regular = {**user_headers, **REMOTE}
    for path in DASHBOARD:
        assert (await client.get("/api/" + path, headers=admin)).status_code == 403
    status = (await client.get("/api/cloud", headers=admin_headers)).json()
    assert status["can_manage_administration"] is True
    assert status["administration_enabled"] is False
    command = {"action": "admin-enable"}
    for headers in (admin, regular, user_headers):
        response = await client.post("/api/cloud", headers=headers, json=command)
        assert response.status_code == 403
    assert not link_remote.administration_enabled(tunnel)

    granted = await client.post("/api/cloud", headers=admin_headers, json=command)
    assert granted.status_code == 200 and granted.json()["administration_enabled"]
    status = (await client.get("/api/cloud", headers=admin)).json()
    assert status["can_manage_administration"] is False
    assert status["administration_enabled"] is True
    route = await client.get("/api/system/link-route", headers=admin)
    assert route.json()["administration_enabled"] is True
    assert "no-store" in route.headers["cache-control"]
    user_route = await client.get("/api/system/link-route", headers=regular)
    assert "administration_enabled" not in user_route.json()

    for path in DASHBOARD:
        assert (await client.get("/api/" + path, headers=admin)).status_code == 200
        assert (await client.get("/api/" + path, headers=regular)).status_code == 403
        assert (await client.get("/api/" + path, headers=REMOTE)).status_code == 401
    assert (
        await client.get("/api/install/wizard/configuration", headers=admin)
    ).status_code == 403
    for action in ("admin-enable", "admin-disable"):
        denied = await client.post("/api/cloud", headers=admin, json={"action": action})
        assert denied.status_code == 403
    assert link_remote.administration_enabled()
    revoked = await client.post(
        "/api/cloud", headers=admin_headers, json={"action": "admin-disable"}
    )
    assert revoked.status_code == 200 and not revoked.json()["administration_enabled"]
    assert (
        await client.get("/api/settings/dashboard", headers=admin)
    ).status_code == 403
    assert (
        await client.get("/api/settings/dashboard", headers=admin_headers)
    ).status_code == 200


async def test_remote_admin_write_needs_both_role_and_grant(
    client, tunnel, admin_headers, user_headers, monkeypatch
):
    pause = AsyncMock(return_value={"paused": True})
    monkeypatch.setattr(
        "streamarr.modules.downloads.services.download_control.DownloadControlService.pause_all",
        pause,
    )
    path = "/api/downloads/control/pause"
    admin = {**admin_headers, **REMOTE}
    assert (await client.post(path, headers=admin)).status_code == 403
    link_remote.set_administration(tunnel, True)
    regular = {**user_headers, **REMOTE}
    assert (await client.post(path, headers=regular)).status_code == 403
    pause.assert_not_awaited()
    assert (await client.post(path, headers=admin)).status_code == 200
    link_remote.set_administration(tunnel, False)
    assert (await client.post(path, headers=admin)).status_code == 403
    pause.assert_awaited_once()


def test_approval_is_specific_to_server_and_link_origin(tunnel, tmp_path, monkeypatch):
    link_remote.set_administration(tunnel, True)
    assert link_remote.administration_enabled()
    with monkeypatch.context() as other:
        other.setenv("STREAMARR_CLOUD_URL", "https://other.example.org")
        assert not link_remote.administration_enabled()
    with monkeypatch.context() as other:
        other.setenv("STREAMARR_CLOUD_DIR", str(tmp_path / "other"))
        second = cloud.key(create=True)
        link_remote.config(second).write_text(
            json.dumps({"origin": cloud.origin(), "host": "second.example.org"})
        )
        assert not link_remote.administration_enabled()
    assert link_remote.administration_enabled()


def test_tunnel_replacement_revokes_approval(tunnel, tmp_path):
    link_remote.set_administration(tunnel, True)
    link_remote.set_administration(tunnel, True)
    assert link_remote.administration_enabled()
    replacement = tmp_path / "replacement"
    replacement.write_bytes(link_remote.config(tunnel).read_bytes())
    replacement.replace(link_remote.config(tunnel))
    assert not link_remote.administration_enabled()
    link_remote.set_administration(tunnel, True)
    link_remote.disable(tunnel)
    assert not link_remote.administration_enabled()
    with pytest.raises(ValueError):
        link_remote.set_administration(tunnel, True)


def test_remote_grant_requires_known_local_peer():
    def peer(host, **scope):
        return Request({"type": "http", "headers": [], "client": (host, 443), **scope})

    assert not can_manage_link_administration(None)
    assert not can_manage_link_administration(peer("8.8.8.8"))
    assert not can_manage_link_administration(
        peer("127.0.0.1", **{"streamarr.unverified_forward": True})
    )
    assert can_manage_link_administration(peer("::1"))
