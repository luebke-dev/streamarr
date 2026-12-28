"""Tests for Coordinator service (JWT token generation + HTTP calls)."""

# ruff: noqa: I001

import os
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from streamarr.modules.computing.services.credentials import create_coordinator_token
from streamarr.modules.gaming.services.coordinator import (
    _browser_websocket_url,
    get_stats,
    launch_session,
    stop_session,
)


# ---------------------------------------------------------------------------
# JWT token generation
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def configured_coordinator(monkeypatch):
    # Other modules can import the service first during full-suite collection.
    monkeypatch.setattr(
        "streamarr.modules.computing.services.credentials.COORDINATOR_JWT_SECRET",
        "test-secret-key-for-testing",
    )
    monkeypatch.setattr(
        "streamarr.modules.computing.services.credentials.COORDINATOR_URL",
        "http://coordinator-test:8080",
    )


class TestCreateCoordinatorToken:
    def test_creates_token_string(self):
        token = create_coordinator_token("user-123")
        assert isinstance(token, str)
        assert len(token) > 0

    def test_token_different_per_call(self):
        t1 = create_coordinator_token("user-1")
        t2 = create_coordinator_token("user-2")
        assert t1 != t2

    def test_custom_expiry(self):
        token = create_coordinator_token("user-1", expires_minutes=60)
        assert len(token) > 0

    def test_scope_claim(self):
        token = create_coordinator_token("user-1", scope="coordinator:admin")
        assert len(token) > 0

    @patch(
        "streamarr.modules.computing.services.credentials.COORDINATOR_JWT_SECRET", ""
    )
    def test_empty_secret_returns_empty(self):
        token = create_coordinator_token("user-1")
        assert token == ""

    def test_token_includes_coordinator_audience(self):
        """Tokens carry aud='coordinator' so they pass the Coordinator audience check."""
        from jose import jwt as jose_jwt

        token = create_coordinator_token("user-1")
        claims = jose_jwt.get_unverified_claims(token)
        assert claims["aud"] == "coordinator"


# ---------------------------------------------------------------------------
# HTTP calls (mocked)
# ---------------------------------------------------------------------------


class TestLaunchSession:
    @pytest.mark.asyncio
    async def test_custom_image_requires_configured_signing_secret(self, monkeypatch):
        monkeypatch.setattr(
            "streamarr.modules.computing.services.credentials.COORDINATOR_JWT_SECRET",
            "",
        )
        with pytest.raises(RuntimeError, match="custom docker_image"):
            await launch_session(
                title="Demo", docker_image="ghcr.io/example/game-runtime:latest"
            )

    @pytest.mark.asyncio
    async def test_launch_session_success(self):
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {"session_id": "sess_1", "ws_url": "ws://..."}
        mock_response.raise_for_status = MagicMock()

        mock_client = AsyncMock()
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=False)
        mock_client.post = AsyncMock(return_value=mock_response)

        with patch(
            "streamarr.modules.gaming.services.coordinator.httpx.AsyncClient",
            return_value=mock_client,
        ):
            result = await launch_session(title="Test Session")

        assert result["session_id"] == "sess_1"
        mock_client.post.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_launch_session_custom_params(self):
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {"session_id": "sess_2"}
        mock_response.raise_for_status = MagicMock()

        mock_client = AsyncMock()
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=False)
        mock_client.post = AsyncMock(return_value=mock_response)

        with patch(
            "streamarr.modules.gaming.services.coordinator.httpx.AsyncClient",
            return_value=mock_client,
        ):
            result = await launch_session(
                title="Custom",
                width=2560,
                height=1440,
                fps=120,
                bitrate_kbps=20000,
                runtime_profile="gow-app",
                docker_image="ghcr.io/example/game-runtime:latest",
                keyboard_layout="de",
                user_id="user-123",
            )

        assert result["session_id"] == "sess_2"
        call_args = mock_client.post.call_args
        payload = call_args.kwargs.get("json") or call_args[1].get("json")
        assert payload["width"] == 2560
        assert payload["runtime_profile"] == "gow-app"
        assert payload["docker_image"] == "ghcr.io/example/game-runtime:latest"
        assert payload["keyboard_layout"] == "de"
        assert "image" not in payload
        assert "base_create_json" not in payload
        assert "container_name" not in payload


class TestLaunchBookkeepingRollback:
    """When atomic bookkeeping is requested (``media_id`` passed) and the
    Redis record fails, the just-launched Coordinator session must be rolled
    back so no verwaiste Session is left behind."""

    @pytest.mark.asyncio
    async def test_rolls_back_on_bookkeeping_failure(self, runner_pool):
        from tests.computing.fixtures import capabilities, node

        host = runner_pool(node("b"), capabilities())
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {"session_id": "sess_rb", "ws_url": "ws://x"}
        mock_response.raise_for_status = MagicMock()

        mock_client = AsyncMock()
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=False)
        mock_client.post = AsyncMock(return_value=mock_response)

        with (
            patch(
                "streamarr.modules.gaming.services.coordinator.httpx.AsyncClient",
                return_value=mock_client,
            ),
            patch(
                "streamarr.modules.gaming.services.coordinator.record_session",
                new_callable=AsyncMock,
                side_effect=RuntimeError("redis down"),
            ),
            patch(
                "streamarr.modules.gaming.services.coordinator.release_session",
                new_callable=AsyncMock,
            ) as release_mock,
            patch(
                "streamarr.modules.gaming.services.coordinator.stop_session",
                new_callable=AsyncMock,
            ) as stop_mock,
        ):
            with pytest.raises(RuntimeError, match="redis down"):
                await launch_session(title="Test", user_id="user-1", media_id="media-1")

        # The orphaned session was cleaned up on both fronts.
        release_mock.assert_awaited_once_with("sess_rb")
        stop_mock.assert_awaited_once()
        assert stop_mock.await_args.args[0] == "sess_rb"
        assert stop_mock.await_args.kwargs["node"] is host

    @pytest.mark.asyncio
    async def test_no_rollback_without_media_id(self):
        """Default call (no media_id) does no bookkeeping and no rollback."""
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {"session_id": "sess_x", "ws_url": "ws://x"}
        mock_response.raise_for_status = MagicMock()

        mock_client = AsyncMock()
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=False)
        mock_client.post = AsyncMock(return_value=mock_response)

        with (
            patch(
                "streamarr.modules.gaming.services.coordinator.httpx.AsyncClient",
                return_value=mock_client,
            ),
            patch(
                "streamarr.modules.gaming.services.coordinator.record_session",
                new_callable=AsyncMock,
            ) as record_mock,
            patch(
                "streamarr.modules.gaming.services.coordinator.release_session",
                new_callable=AsyncMock,
            ) as release_mock,
        ):
            result = await launch_session(title="Test", user_id="user-1")

        assert result["session_id"] == "sess_x"
        record_mock.assert_not_awaited()
        release_mock.assert_not_awaited()


class TestBrowserWebSocketUrl:
    @patch("streamarr.modules.gaming.services.coordinator.COORDINATOR_PUBLIC_URL", "")
    def test_keeps_relative_url_without_public_url(self):
        assert _browser_websocket_url("/api/coordinator-ws/sess_1") == (
            "/api/coordinator-ws/sess_1"
        )

    @patch(
        "streamarr.modules.gaming.services.coordinator.COORDINATOR_PUBLIC_URL",
        "https://streamarr.example",
    )
    def test_resolves_relative_url_with_public_url(self):
        assert _browser_websocket_url("/api/coordinator-ws/sess_1") == (
            "wss://streamarr.example/api/coordinator-ws/sess_1"
        )

    @patch("streamarr.modules.gaming.services.coordinator.COORDINATOR_PUBLIC_URL", "")
    def test_empty_public_url_stays_domain_agnostic(self):
        """An unset public URL must stay relative so ANY host can stream.

        Regression: a configured ``COORDINATOR_PUBLIC_URL`` pins every session's
        WebSocket to that one host, so opening the app on a second valid
        hostname handed the browser a cross-origin ``wss://other-host/...`` and
        the stream died with a WebSocket error. Relative is the safe default:
        the WS is proxied same-origin by the backend's nginx, so the browser
        resolves it against whichever host the user actually came in on.
        """
        url = _browser_websocket_url("/api/coordinator-ws/s")
        assert url == "/api/coordinator-ws/s"
        assert not url.startswith(("ws://", "wss://"))

    @patch(
        "streamarr.modules.gaming.services.coordinator.COORDINATOR_PUBLIC_URL",
        "https://configured.example",
    )
    def test_absolute_url_from_coordinator_is_never_rewritten(self):
        # If coordinator ever hands back an absolute URL itself, it wins as-is.
        assert _browser_websocket_url("wss://explicit.example/ws/s") == (
            "wss://explicit.example/ws/s"
        )

    @patch(
        "streamarr.modules.gaming.services.coordinator.COORDINATOR_PUBLIC_URL",
        "https://configured.example",
    )
    def test_empty_ws_url_stays_empty(self):
        assert _browser_websocket_url("") == ""

    @patch(
        "streamarr.modules.gaming.services.coordinator.COORDINATOR_PUBLIC_URL",
        "http://plain.example",
    )
    def test_http_public_url_downgrades_to_ws(self):
        assert _browser_websocket_url("/api/coordinator-ws/s") == (
            "ws://plain.example/api/coordinator-ws/s"
        )


class TestStopSession:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("parked", [True, False, None])
    async def test_stop_session_success(self, parked):
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {"status": "stopped"}
        mock_response.raise_for_status = MagicMock()

        mock_client = AsyncMock()
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=False)
        mock_client.post = AsyncMock(return_value=mock_response)

        with patch(
            "streamarr.modules.gaming.services.coordinator.httpx.AsyncClient",
            return_value=mock_client,
        ):
            result = await stop_session(
                "sess_1", user_id="user-1", expected_parked=parked
            )

        expected = {"session_id": "sess_1"}
        if parked is not None:
            expected["expected_parked"] = parked
        assert mock_client.post.await_args.kwargs["json"] == expected

        assert result["status"] == "stopped"


class TestGetStats:
    @pytest.mark.asyncio
    async def test_get_stats_success(self):
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {"cpu": 45.0, "memory_mb": 512}
        mock_response.raise_for_status = MagicMock()

        mock_client = AsyncMock()
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=False)
        mock_client.get = AsyncMock(return_value=mock_response)

        with patch(
            "streamarr.modules.gaming.services.coordinator.httpx.AsyncClient",
            return_value=mock_client,
        ):
            result = await get_stats("sess_1", user_id="user-1")

        assert result["cpu"] == 45.0
        assert result["memory_mb"] == 512


@pytest.mark.asyncio
async def test_concurrent_launchers_reserve_one_shared_profile(monkeypatch):
    import asyncio
    import uuid

    import redis.asyncio
    from streamarr.modules.gaming.services import coordinator

    cache = redis.asyncio.from_url(os.environ["REDIS_URL"], decode_responses=True)
    monkeypatch.setattr(coordinator, "get_redis", AsyncMock(return_value=cache))
    owner = str(uuid.uuid4())
    profile = owner + "-steam"

    async def reserve(target, key=profile):
        return await coordinator.reserve_session_slot(
            owner, 5, app_id=key, media_id=target
        )

    try:
        attempts = await asyncio.gather(
            reserve("store"), reserve("game"), return_exceptions=True
        )
        assert (
            sum(isinstance(result, coordinator.ProfileInUse) for result in attempts)
            == 1
        )
        token = next(result for result in attempts if isinstance(result, str))
        assert await reserve("other", profile + "-extra")
        await coordinator.release_session_slot(owner, token)
        assert await reserve("store")
    finally:
        await cache.delete(coordinator._user_set_key(owner))
        await cache.aclose()


@pytest.mark.asyncio
async def test_live_games_extend_their_slot_without_resetting_start_time(
    monkeypatch, runner_pool
):
    from tests.computing.fixtures import capabilities, node

    runner_pool(node(), capabilities())
    import httpx
    import redis.asyncio

    from streamarr.modules.gaming.services import coordinator

    cache = redis.asyncio.from_url(os.environ["REDIS_URL"], decode_responses=True)
    monkeypatch.setattr(coordinator, "get_redis", AsyncMock(return_value=cache))
    response = httpx.Response(
        200,
        request=httpx.Request("GET", "http://runner/api/sessions"),
        json={
            "sessions": [
                {
                    "session_id": "game",
                    "media_id": "app",
                    "title": "Game",
                    "devices": 0,
                    "parked": False,
                }
            ]
        },
    )
    try:
        started = await coordinator.record_session(
            user_id="me", session_id="game", media_id="app"
        )
        initial = started - coordinator.SESSION_BOOKKEEPING_SECONDS + 10
        key = coordinator._user_set_key("me")
        await cache.zadd(
            key, {"game": initial, "gone": initial, "reserve:loading": started - 61}
        )
        await cache.expire(coordinator._session_key("game"), 10)
        with patch.object(httpx.AsyncClient, "get", return_value=response):
            sessions, _ = await coordinator.owned_sessions("me")
        assert sessions[0]["devices"] == 0 and not sessions[0]["parked"]
        assert await cache.zscore(key, "game") >= started
        assert await cache.zscore(key, "gone") is None
        assert await cache.zscore(key, "reserve:loading") is not None
        assert await cache.ttl(coordinator._session_key("game")) > 3600
        assert (
            float((await coordinator.get_session_record("game"))["started_at"])
            == started
        )
        assert await coordinator.reserve_session_slot("me", 2) is None
    finally:
        await cache.aclose()


@pytest.mark.asyncio
async def test_launch_runner_limits():
    env = {
        "STREAMARR_CPU_MILLIS": "3500",
        "STREAMARR_MEMORY_MB": "4096",
        "STREAMARR_MAX_FPS": "60",
        "STREAMARR_MAX_KBPS": "25000",
        "GAME_ARGS": "-windowed",
    }
    client = AsyncMock()
    client.__aenter__.return_value = client
    client.post.return_value = MagicMock(status_code=200)
    client.post.return_value.json.return_value = {
        "session_id": "x",
        "ws_url": "ws://host",
    }
    with patch(
        "streamarr.modules.gaming.services.coordinator.httpx.AsyncClient",
        return_value=client,
    ):
        await launch_session(app_env=env, fps=120, bitrate_kbps=14000)
    payload = client.post.await_args.kwargs["json"]
    assert payload["app_env"] == {"GAME_ARGS": "-windowed"}
    assert payload["runner_limits"] == {"cpu_millis": 3500, "memory_mb": 4096}
    assert (payload["fps"], payload["bitrate_kbps"]) == (60, 14000)
    assert len(env) == 5


@pytest.mark.asyncio
async def test_partial_snapshot_does_not_close_a_disconnected_game(monkeypatch):
    from streamarr.modules.gaming.services import coordinator

    cache = AsyncMock()
    cache.zrangebyscore.return_value = [("held", 0), ("gone", 0)]
    monkeypatch.setattr(coordinator, "get_redis", AsyncMock(return_value=cache))
    monkeypatch.setattr(
        coordinator,
        "_game_snapshots",
        AsyncMock(return_value=([], {"default": []}, {"a" * 32})),
    )
    monkeypatch.setattr(
        coordinator,
        "get_session_record",
        AsyncMock(
            side_effect=lambda sid: {
                "runner_id": "a" * 32 if sid == "held" else "default"
            }
        ),
    )
    with pytest.raises(coordinator.runners.Unavailable):
        await coordinator.owned_sessions("me", require_complete=True)
    cache.zrem.assert_not_awaited()
    assert await coordinator.owned_sessions("me") == ([], [])
    cache.zrem.assert_awaited_once_with(coordinator._user_set_key("me"), "gone")


@patch(
    "streamarr.modules.gaming.services.coordinator.COORDINATOR_PUBLIC_URL",
    "https://primary.example",
)
def test_rejoin_uses_owner_proxy_for_remote_hosts():
    from streamarr.modules.gaming.services.coordinator import session_websocket_url

    assert (
        session_websocket_url("sid") == "wss://primary.example/api/coordinator-ws/sid"
    )
    assert (
        session_websocket_url("sid", "b" * 32, "wss://worker.example/private")
        == "/api/coordinator-ws/sid"
    )
    assert session_websocket_url("sid", "b" * 32) == "/api/coordinator-ws/sid"


def test_session_clock_is_owned_by_the_coordinator_and_separate_from_input_idle():
    from streamarr.modules.gaming.services.coordinator import _session_times

    row = {
        "devices": 0,
        "parked": True,
        "play_seconds": 54,
        "parked_seconds": 480,
        "park_remaining_seconds": 720,
        "input_idle_seconds": 560,
    }
    assert _session_times(row) == {
        "parked": True,
        "play_seconds": 54,
        "parked_seconds": 480,
        "park_remaining_seconds": 720,
    }
    # The last viewer can be a guest, even with no owner device left.
    assert _session_times({**row, "parked": False}) == {
        "parked": False,
        "play_seconds": 54,
    }
    assert _session_times(
        {"devices": 0, "play_seconds": -1, "parked_seconds": True}
    ) == {"parked": True}
