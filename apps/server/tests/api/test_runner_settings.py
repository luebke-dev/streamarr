"""Admin boundary and request contract for the live Coordinator configuration."""

from unittest.mock import AsyncMock, patch

import httpx
import pytest

from streamarr.modules.computing.services import credentials
from streamarr.modules.gaming.services import coordinator

PAYLOAD = {
    "revision": 0,
    "preview_encoders": 2,
    "preview_hardware_only": False,
    "stun_server": "stun://stun.example.org:3478",
    "turn_server": "turn:relay.example.org:3478",
    "turn_username": "player",
    "max_sessions_global": 4,
    "max_sessions_per_user": 2,
    "session_timeout_secs": 3600,
    "reconnect_grace_secs": 3600,
    "twitch_grace_secs": 120,
    "ws_ticket_ttl_secs": 120,
    "gow_image": "registry.example.org/gaming:stable",
    "gow_compositor": "sway",
}
WRITE = "/api/game-runtimes/settings"


@pytest.fixture
def runner():
    with patch(
        "streamarr.modules.gaming.routes.game_runtimes.save_runner_settings"
    ) as save:
        yield save


async def test_settings_are_admin_only(client, user_headers, admin_headers, runner):
    secret = "local-example"
    request = {**PAYLOAD, "turn_password": secret}
    runner.return_value = {**request, "revision": 1, "turn_password_set": True}
    assert (await client.put(WRITE, json=request)).status_code in (401, 403)
    assert (
        await client.put(WRITE, json=request, headers=user_headers)
    ).status_code == 403
    runner.assert_not_awaited()
    result = await client.put(WRITE, json=request, headers=admin_headers)
    assert result.status_code == 200
    assert "no-store" in result.headers["cache-control"]
    assert secret not in result.text
    assert result.json() == {**PAYLOAD, "revision": 1, "turn_password_set": True}
    assert runner.await_args.args[1] == request


async def test_host_preferences_round_trip(client, admin_headers, runner):
    request = {
        **PAYLOAD,
        "preview_encoders": 0,
        "preview_hardware_only": True,
        "prefer_vulkan": True,
        "hostname": "Games",
        "dump_container_logs": False,
    }
    runner.return_value = {**request, "revision": 1, "turn_password_set": False}
    result = await client.put(WRITE, json=request, headers=admin_headers)
    assert result.status_code == 200
    assert result.json()["prefer_vulkan"] is True
    for field in (
        "hostname",
        "prefer_vulkan",
        "dump_container_logs",
        "preview_encoders",
        "preview_hardware_only",
    ):
        assert (
            result.json()[field] == runner.await_args.args[1][field] == request[field]
        )


@pytest.mark.parametrize(
    "field,value",
    [
        ("gow_compositor", "unknown"),
        ("preview_encoders", -1),
        ("preview_encoders", 5),
        ("preview_encoders", True),
        ("preview_hardware_only", "true"),
        ("prefer_vulkan", "true"),
        ("dump_container_logs", "true"),
        ("hostname", ""),
        ("hostname", "x" * 81),
        ("twitch_grace_secs", -1),
        ("max_sessions_per_user", -1),
        ("ws_ticket_ttl_secs", 1),
        ("allowed_registries", ["other.example.org"]),
        ("jwt_secret", "forbidden"),
        ("allowed_mount_prefixes", ["/"]),
    ],
)
async def test_rejects_bad_limits_and_trust_boundary_changes(
    client, admin_headers, runner, field, value
):
    res = await client.put(WRITE, json={**PAYLOAD, field: value}, headers=admin_headers)
    assert res.status_code == 422
    runner.assert_not_awaited()


@pytest.mark.parametrize(
    "status,expected", [(409, 409), (422, 422), (401, 503), (500, 503)]
)
async def test_runner_errors_never_leak_credentials(
    client, admin_headers, runner, status, expected
):
    err = httpx.Response(
        status,
        request=httpx.Request("PUT", "https://runner.example.org"),
        text="secret-from-runner",
    )
    runner.side_effect = httpx.HTTPStatusError(
        "upstream", request=err.request, response=err
    )
    result = await client.put(WRITE, json=PAYLOAD, headers=admin_headers)
    assert result.status_code == expected
    assert "secret-from-runner" not in result.text


async def test_only_signed_runner_requests_and_distinct_scopes(monkeypatch):
    monkeypatch.setattr(credentials, "COORDINATOR_JWT_SECRET", "")
    with patch.object(httpx.AsyncClient, "request", new_callable=AsyncMock) as send:
        with pytest.raises(RuntimeError):
            await coordinator.save_runner_settings("admin", PAYLOAD)
        send.assert_not_awaited()
        monkeypatch.setattr(credentials, "COORDINATOR_JWT_SECRET", "test")
        send.return_value = httpx.Response(
            200, request=httpx.Request("GET", "https://runner.example.org"), json={}
        )
        with patch.object(coordinator.runners.Host, "headers", return_value={}) as auth:
            await coordinator.runner_inventory("admin")
            auth.assert_called_once_with("admin", scope="coordinator:inventory")
            await coordinator.save_runner_settings("admin", PAYLOAD)
            auth.assert_called_with("admin", scope="coordinator:configure")
            assert send.await_args.args[0] == "PUT"
            assert send.await_args.args[1].endswith("/api/runner-settings")
            assert send.await_args.kwargs["json"] == PAYLOAD
