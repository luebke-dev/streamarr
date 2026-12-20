"""Tests for Lightrays service (JWT token generation + HTTP calls)."""

# ruff: noqa: I001

import os
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from streamarr.modules.gaming.services.lightrays import (
    _browser_websocket_url,
    create_lightrays_token,
    get_stats,
    launch_session,
    stop_session,
)


# ---------------------------------------------------------------------------
# JWT token generation
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def configured_lightrays(monkeypatch):
    # Other modules can import the service first during full-suite collection.
    monkeypatch.setattr("streamarr.modules.gaming.services.lightrays.LIGHTRAYS_JWT_SECRET", "test-secret-key-for-testing")
    monkeypatch.setattr("streamarr.modules.gaming.services.lightrays.LIGHTRAYS_URL", "http://lightrays-test:8080")


class TestCreateLightraysToken:
    def test_creates_token_string(self):
        token = create_lightrays_token("user-123")
        assert isinstance(token, str)
        assert len(token) > 0

    def test_token_different_per_call(self):
        t1 = create_lightrays_token("user-1")
        t2 = create_lightrays_token("user-2")
        assert t1 != t2

    def test_custom_expiry(self):
        token = create_lightrays_token("user-1", expires_minutes=60)
        assert len(token) > 0

    def test_scope_claim(self):
        token = create_lightrays_token("user-1", scope="lightrays:admin")
        assert len(token) > 0

    @patch("streamarr.modules.gaming.services.lightrays.LIGHTRAYS_JWT_SECRET", "")
    def test_empty_secret_returns_empty(self):
        token = create_lightrays_token("user-1")
        assert token == ""

    def test_token_includes_lightrays_audience(self):
        """Tokens carry aud='lightrays' so they pass Lightrays' aud check."""
        from jose import jwt as jose_jwt

        token = create_lightrays_token("user-1")
        claims = jose_jwt.get_unverified_claims(token)
        assert claims["aud"] == "lightrays"


# ---------------------------------------------------------------------------
# HTTP calls (mocked)
# ---------------------------------------------------------------------------

class TestLaunchSession:
    @pytest.mark.asyncio
    async def test_custom_image_requires_configured_signing_secret(self, monkeypatch):
        monkeypatch.setattr("streamarr.modules.gaming.services.lightrays.LIGHTRAYS_JWT_SECRET", "")
        with pytest.raises(RuntimeError, match="custom docker_image"):
            await launch_session(title="Demo", docker_image="ghcr.io/example/game-runtime:latest")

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

        with patch("streamarr.modules.gaming.services.lightrays.httpx.AsyncClient", return_value=mock_client):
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

        with patch("streamarr.modules.gaming.services.lightrays.httpx.AsyncClient", return_value=mock_client):
            result = await launch_session(
                title="Custom",
                width=2560,
                height=1440,
                fps=120,
                bitrate_kbps=20000,
                runtime_profile="gow-steam",
                docker_image="ghcr.io/example/game-runtime:latest",
                keyboard_layout="de",
                user_id="user-123",
            )

        assert result["session_id"] == "sess_2"
        call_args = mock_client.post.call_args
        payload = call_args.kwargs.get("json") or call_args[1].get("json")
        assert payload["width"] == 2560
        assert payload["runtime_profile"] == "gow-steam"
        assert payload["docker_image"] == "ghcr.io/example/game-runtime:latest"
        assert payload["keyboard_layout"] == "de"
        assert "image" not in payload
        assert "base_create_json" not in payload
        assert "container_name" not in payload


class TestLaunchBookkeepingRollback:
    """When atomic bookkeeping is requested (``media_id`` passed) and the
    Redis record fails, the just-launched Lightrays session must be rolled
    back so no verwaiste Session is left behind."""

    @pytest.mark.asyncio
    async def test_rolls_back_on_bookkeeping_failure(self):
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {"session_id": "sess_rb", "ws_url": "ws://x"}
        mock_response.raise_for_status = MagicMock()

        mock_client = AsyncMock()
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=False)
        mock_client.post = AsyncMock(return_value=mock_response)

        with patch(
            "streamarr.modules.gaming.services.lightrays.httpx.AsyncClient", return_value=mock_client
        ), patch(
            "streamarr.modules.gaming.services.lightrays.record_session",
            new_callable=AsyncMock,
            side_effect=RuntimeError("redis down"),
        ), patch(
            "streamarr.modules.gaming.services.lightrays.release_session", new_callable=AsyncMock
        ) as release_mock, patch(
            "streamarr.modules.gaming.services.lightrays.stop_session", new_callable=AsyncMock
        ) as stop_mock:
            with pytest.raises(RuntimeError, match="redis down"):
                await launch_session(
                    title="Test", user_id="user-1", media_id="media-1"
                )

        # The orphaned session was cleaned up on both fronts.
        release_mock.assert_awaited_once_with("sess_rb")
        stop_mock.assert_awaited_once()
        assert stop_mock.await_args.args[0] == "sess_rb"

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

        with patch(
            "streamarr.modules.gaming.services.lightrays.httpx.AsyncClient", return_value=mock_client
        ), patch(
            "streamarr.modules.gaming.services.lightrays.record_session", new_callable=AsyncMock
        ) as record_mock, patch(
            "streamarr.modules.gaming.services.lightrays.release_session", new_callable=AsyncMock
        ) as release_mock:
            result = await launch_session(title="Test", user_id="user-1")

        assert result["session_id"] == "sess_x"
        record_mock.assert_not_awaited()
        release_mock.assert_not_awaited()


class TestBrowserWebSocketUrl:
    @patch("streamarr.modules.gaming.services.lightrays.LIGHTRAYS_PUBLIC_URL", "")
    def test_keeps_relative_url_without_public_url(self):
        assert _browser_websocket_url("/api/lightrays-ws/sess_1") == (
            "/api/lightrays-ws/sess_1"
        )

    @patch("streamarr.modules.gaming.services.lightrays.LIGHTRAYS_PUBLIC_URL", "https://streamarr.example")
    def test_resolves_relative_url_with_public_url(self):
        assert _browser_websocket_url("/api/lightrays-ws/sess_1") == (
            "wss://streamarr.example/api/lightrays-ws/sess_1"
        )

    @patch("streamarr.modules.gaming.services.lightrays.LIGHTRAYS_PUBLIC_URL", "")
    def test_empty_public_url_stays_domain_agnostic(self):
        """An unset public URL must stay relative so ANY host can stream.

        Regression: a configured ``LIGHTRAYS_PUBLIC_URL`` pins every session's
        WebSocket to that one host, so opening the app on a second valid
        hostname handed the browser a cross-origin ``wss://other-host/...`` and
        the stream died with a WebSocket error. Relative is the safe default:
        the WS is proxied same-origin by the backend's nginx, so the browser
        resolves it against whichever host the user actually came in on.
        """
        url = _browser_websocket_url("/api/lightrays-ws/s")
        assert url == "/api/lightrays-ws/s"
        assert not url.startswith(("ws://", "wss://"))

    @patch(
        "streamarr.modules.gaming.services.lightrays.LIGHTRAYS_PUBLIC_URL",
        "https://configured.example",
    )
    def test_absolute_url_from_lightrays_is_never_rewritten(self):
        # If lightrays ever hands back an absolute URL itself, it wins as-is.
        assert _browser_websocket_url("wss://explicit.example/ws/s") == (
            "wss://explicit.example/ws/s"
        )

    @patch(
        "streamarr.modules.gaming.services.lightrays.LIGHTRAYS_PUBLIC_URL",
        "https://configured.example",
    )
    def test_empty_ws_url_stays_empty(self):
        assert _browser_websocket_url("") == ""

    @patch("streamarr.modules.gaming.services.lightrays.LIGHTRAYS_PUBLIC_URL", "http://plain.example")
    def test_http_public_url_downgrades_to_ws(self):
        assert _browser_websocket_url("/api/lightrays-ws/s") == (
            "ws://plain.example/api/lightrays-ws/s"
        )


class TestStopSession:
    @pytest.mark.asyncio
    async def test_stop_session_success(self):
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {"status": "stopped"}
        mock_response.raise_for_status = MagicMock()

        mock_client = AsyncMock()
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=False)
        mock_client.post = AsyncMock(return_value=mock_response)

        with patch("streamarr.modules.gaming.services.lightrays.httpx.AsyncClient", return_value=mock_client):
            result = await stop_session("sess_1", user_id="user-1")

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

        with patch("streamarr.modules.gaming.services.lightrays.httpx.AsyncClient", return_value=mock_client):
            result = await get_stats("sess_1", user_id="user-1")

        assert result["cpu"] == 45.0
        assert result["memory_mb"] == 512


class TestSessionTimeoutAlignment:
    """Streamarr's Redis TTL must align with Lightrays' idle-session timeout.

    The Lightrays-side reaper drops sessions after
    ``LIGHTRAYS_SESSION_TIMEOUT_SECS``; Streamarr's bookkeeping should age
    out on the same schedule plus a 60s grace so we don't prune a
    session that Lightrays is still finalising.
    """

    def test_defaults_to_one_hour_plus_grace(self):
        from streamarr.modules.gaming.services import lightrays as lr_module

        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("LIGHTRAYS_SESSION_TIMEOUT_SECS", None)
            assert lr_module._load_session_max_seconds() == 3600 + 60

    def test_picks_up_configured_value(self):
        from streamarr.modules.gaming.services import lightrays as lr_module

        with patch.dict(os.environ, {"LIGHTRAYS_SESSION_TIMEOUT_SECS": "1800"}):
            assert lr_module._load_session_max_seconds() == 1800 + 60

    def test_falls_back_on_invalid_value(self):
        from streamarr.modules.gaming.services import lightrays as lr_module

        with patch.dict(os.environ, {"LIGHTRAYS_SESSION_TIMEOUT_SECS": "not-a-number"}):
            assert lr_module._load_session_max_seconds() == 3600 + 60

    def test_negative_values_clamped_to_zero(self):
        """A non-positive timeout disables the Lightrays reaper; Streamarr
        should still keep at least the grace window so reads don't prune
        actively-live entries."""
        from streamarr.modules.gaming.services import lightrays as lr_module

        with patch.dict(os.environ, {"LIGHTRAYS_SESSION_TIMEOUT_SECS": "-1"}):
            assert lr_module._load_session_max_seconds() == 0 + 60


@pytest.mark.asyncio
async def test_launch_runner_limits():
    env = {"STREAMARR_CPU_MILLIS": "3500", "STREAMARR_MEMORY_MB": "4096",
           "STREAMARR_MAX_FPS": "60", "STREAMARR_MAX_KBPS": "25000", "GAME_ARGS": "-windowed"}
    client = AsyncMock()
    client.__aenter__.return_value = client
    client.post.return_value = MagicMock(status_code=200)
    client.post.return_value.json.return_value = {"session_id":"x", "ws_url":"ws://host"}
    with patch("streamarr.modules.gaming.services.lightrays.httpx.AsyncClient", return_value=client):
        await launch_session(app_env=env, fps=120, bitrate_kbps=14000)
    payload = client.post.await_args.kwargs["json"]
    assert payload["app_env"] == {"GAME_ARGS": "-windowed"}
    assert payload["runner_limits"] == {"cpu_millis": 3500, "memory_mb": 4096}
    assert (payload["fps"], payload["bitrate_kbps"]) == (60, 14000)
    assert len(env) == 5
