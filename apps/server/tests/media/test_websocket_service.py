"""Tests for WebSocketManager, WebSocketConnection, and device status helpers."""

import asyncio
import json
import logging
from unittest.mock import AsyncMock, MagicMock, patch

import fakeredis.aioredis
import pytest
from starlette.websockets import WebSocketDisconnected

from streamarr.core.logging import JSONFormatter, TextFormatter
from streamarr.infrastructure.messaging.redis_event import RedisEventService
from streamarr.infrastructure.messaging.websocket import (
    RemoteControlError,
    WebSocketConnection,
    WebSocketManager,
    get_device_status_callback,
    set_device_status_callback,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_ws() -> AsyncMock:
    """Create a mock FastAPI WebSocket."""
    ws = AsyncMock()
    ws.accept = AsyncMock()
    ws.send_json = AsyncMock()
    ws.close = AsyncMock()
    return ws


# ---------------------------------------------------------------------------
# WebSocketConnection
# ---------------------------------------------------------------------------

class TestWebSocketConnection:
    @pytest.mark.asyncio
    async def test_send_event(self):
        ws = _make_ws()
        conn = WebSocketConnection(ws, user_id="u1", device_id="d1")

        await conn.send_event("test", {"key": "value"})

        ws.send_json.assert_awaited_once()
        payload = ws.send_json.call_args[0][0]
        assert payload["event"] == "test"
        assert payload["data"] == {"key": "value"}
        assert "timestamp" in payload

    @pytest.mark.asyncio
    async def test_send_event_failure_raises(self):
        ws = _make_ws()
        ws.send_json.side_effect = RuntimeError("closed")
        conn = WebSocketConnection(ws, user_id="u1")

        with pytest.raises(RuntimeError):
            await conn.send_event("fail", {})

    def test_attributes(self):
        ws = _make_ws()
        conn = WebSocketConnection(ws, user_id="u1", device_id="d1")
        assert conn.user_id == "u1"
        assert conn.device_id == "d1"
        assert conn.subscriptions == set()


# ---------------------------------------------------------------------------
# Device status callback helpers
# ---------------------------------------------------------------------------

class TestDeviceStatusCallback:
    def test_set_and_get_callback(self):
        cb = MagicMock()
        set_device_status_callback(cb)
        assert get_device_status_callback() is cb
        # Clean up
        set_device_status_callback(None)

    def test_default_none(self):
        set_device_status_callback(None)
        assert get_device_status_callback() is None


# ---------------------------------------------------------------------------
# WebSocketManager – connect / disconnect
# ---------------------------------------------------------------------------

class TestWebSocketManagerConnect:
    @pytest.mark.asyncio
    async def test_connect_and_disconnect(self):
        with patch("streamarr.infrastructure.messaging.websocket.get_redis_event_service") as mock_redis:
            mock_svc = MagicMock()
            mock_svc.subscribe = AsyncMock()
            mock_svc.unsubscribe = AsyncMock()
            mock_redis.return_value = mock_svc

            mgr = WebSocketManager()
            ws = _make_ws()
            conn = await mgr.connect(ws, user_id="u1", device_id="d1")

            assert mgr.get_connection_count() == 1
            assert conn.user_id == "u1"
            ws.accept.assert_awaited_once()

            # WebSocket should have received "connected" message
            ws.send_json.assert_awaited()

            await mgr.disconnect(conn)
            assert mgr.get_connection_count() == 0


# ---------------------------------------------------------------------------
# WebSocketManager – subscriptions
# ---------------------------------------------------------------------------

class TestSubscriptions:
    @pytest.mark.asyncio
    async def test_subscribe_and_unsubscribe(self):
        with patch("streamarr.infrastructure.messaging.websocket.get_redis_event_service") as mock_redis:
            mock_svc = MagicMock()
            mock_svc.subscribe = AsyncMock()
            mock_svc.unsubscribe = AsyncMock()
            mock_redis.return_value = mock_svc

            mgr = WebSocketManager()
            ws = _make_ws()
            conn = await mgr.connect(ws, user_id="u1")

            await mgr.subscribe(conn, "episode", "ep-123")
            assert "episode:ep-123" in conn.subscriptions
            assert mgr.get_subscription_count("episode", "ep-123") == 1

            await mgr.unsubscribe(conn, "episode", "ep-123")
            assert "episode:ep-123" not in conn.subscriptions
            assert mgr.get_subscription_count("episode", "ep-123") == 0

            await mgr.disconnect(conn)

    @pytest.mark.asyncio
    async def test_subscribe_idempotent(self):
        with patch("streamarr.infrastructure.messaging.websocket.get_redis_event_service") as mock_redis:
            mock_svc = MagicMock()
            mock_svc.subscribe = AsyncMock()
            mock_svc.unsubscribe = AsyncMock()
            mock_redis.return_value = mock_svc

            mgr = WebSocketManager()
            ws = _make_ws()
            conn = await mgr.connect(ws, user_id="u1")

            await mgr.subscribe(conn, "episode", "ep-1")
            await mgr.subscribe(conn, "episode", "ep-1")
            assert mgr.get_subscription_count("episode", "ep-1") == 1

            await mgr.disconnect(conn)


# ---------------------------------------------------------------------------
# WebSocketManager – handle_message
# ---------------------------------------------------------------------------

class TestHandleMessage:
    @pytest.mark.asyncio
    async def test_handle_subscribe_message(self):
        with patch("streamarr.infrastructure.messaging.websocket.get_redis_event_service") as mock_redis:
            mock_svc = MagicMock()
            mock_svc.subscribe = AsyncMock()
            mock_svc.unsubscribe = AsyncMock()
            mock_redis.return_value = mock_svc

            mgr = WebSocketManager()
            ws = _make_ws()
            conn = await mgr.connect(ws, user_id="u1")

            await mgr.handle_message(
                conn,
                {"action": "subscribe", "resource_type": "movie", "resource_id": "m1"},
            )
            assert "movie:m1" in conn.subscriptions

            await mgr.disconnect(conn)

    @pytest.mark.asyncio
    async def test_handle_ping(self):
        with patch("streamarr.infrastructure.messaging.websocket.get_redis_event_service") as mock_redis:
            mock_svc = MagicMock()
            mock_svc.subscribe = AsyncMock()
            mock_svc.unsubscribe = AsyncMock()
            mock_redis.return_value = mock_svc

            mgr = WebSocketManager()
            ws = _make_ws()
            conn = await mgr.connect(ws, user_id="u1")

            await mgr.handle_message(conn, {"action": "ping"})

            # Should have sent a pong
            calls = ws.send_json.call_args_list
            pong_found = any(c[0][0].get("event") == "pong" for c in calls)
            assert pong_found

            await mgr.disconnect(conn)

    @pytest.mark.asyncio
    async def test_handle_unknown_action(self):
        with patch("streamarr.infrastructure.messaging.websocket.get_redis_event_service") as mock_redis:
            mock_svc = MagicMock()
            mock_svc.subscribe = AsyncMock()
            mock_svc.unsubscribe = AsyncMock()
            mock_redis.return_value = mock_svc

            mgr = WebSocketManager()
            ws = _make_ws()
            conn = await mgr.connect(ws, user_id="u1")

            await mgr.handle_message(conn, {"action": "bogus"})

            calls = ws.send_json.call_args_list
            error_found = any(c[0][0].get("event") == "error" for c in calls)
            assert error_found

            await mgr.disconnect(conn)

    @pytest.mark.asyncio
    async def test_handle_subscribe_missing_fields(self):
        with patch("streamarr.infrastructure.messaging.websocket.get_redis_event_service") as mock_redis:
            mock_svc = MagicMock()
            mock_svc.subscribe = AsyncMock()
            mock_svc.unsubscribe = AsyncMock()
            mock_redis.return_value = mock_svc

            mgr = WebSocketManager()
            ws = _make_ws()
            conn = await mgr.connect(ws, user_id="u1")

            await mgr.handle_message(conn, {"action": "subscribe"})

            calls = ws.send_json.call_args_list
            error_found = any(c[0][0].get("event") == "error" for c in calls)
            assert error_found

            await mgr.disconnect(conn)


# ---------------------------------------------------------------------------
# WebSocketManager – broadcast and utility
# ---------------------------------------------------------------------------

class TestBroadcastAndUtility:
    @pytest.mark.asyncio
    async def test_broadcast_to_resource(self):
        with patch("streamarr.infrastructure.messaging.websocket.get_redis_event_service") as mock_redis:
            mock_svc = MagicMock()
            mock_svc.subscribe = AsyncMock()
            mock_svc.unsubscribe = AsyncMock()
            mock_svc.publish = AsyncMock()
            mock_redis.return_value = mock_svc

            mgr = WebSocketManager()
            await mgr.broadcast_to_resource("episode", "ep-1", "progress", {"pct": 50})

            mock_svc.publish.assert_awaited_once_with(
                channel="episode:ep-1",
                event="progress",
                data={"pct": 50},
            )

    @pytest.mark.asyncio
    async def test_connected_device_ids_for_user(self):
        with patch("streamarr.infrastructure.messaging.websocket.get_redis_event_service") as mock_redis:
            mock_svc = MagicMock()
            mock_svc.subscribe = AsyncMock()
            mock_svc.unsubscribe = AsyncMock()
            mock_redis.return_value = mock_svc

            mgr = WebSocketManager()
            ws1 = _make_ws()
            ws2 = _make_ws()

            conn1 = await mgr.connect(ws1, user_id="u1", device_id="d1")
            conn2 = await mgr.connect(ws2, user_id="u1", device_id="d2")

            device_ids = mgr.get_connected_device_ids_for_user("u1")
            assert device_ids == {"d1", "d2"}

            all_ids = mgr.get_all_connected_device_ids()
            assert all_ids == {"d1", "d2"}

            await mgr.disconnect(conn1)
            await mgr.disconnect(conn2)


# ---------------------------------------------------------------------------
# Cross-replica command routing and presence (multi-process scalability)
# ---------------------------------------------------------------------------

class TestCrossReplicaRouting:
    """The socket may live on another backend replica. Presence/routing must
    consult Redis instead of the process-local ``_connections`` map."""

    @pytest.fixture
    async def replica(self):
        server = fakeredis.FakeServer()
        workers = []

        def start():
            events = RedisEventService()
            events._redis = fakeredis.aioredis.FakeRedis(server=server, decode_responses=True)
            with patch("streamarr.infrastructure.messaging.websocket.get_redis_event_service", return_value=events):
                worker = WebSocketManager()
            workers.append((worker, events))
            return worker

        yield start
        for worker, events in workers:
            await worker.drain()
            await events.stop()

    @staticmethod
    async def _pause(reader, player):
        delivered = asyncio.Event()
        player.send_json.side_effect = lambda data: (
            delivered.set() if data["event"] == "remote_control" else None
        )
        result = await reader.send_remote_control_command(
            user_id="owner", target_device_id="desktop", command="pause"
        )
        assert result["status"] == "sent"
        await asyncio.wait_for(delivered.wait(), timeout=2)
        assert any(
            sent.args[0]["event"] == "remote_control" and sent.args[0]["data"]["command"] == "pause"
            for sent in player.send_json.await_args_list
        )

    @pytest.mark.asyncio
    @pytest.mark.parametrize("failure", [RuntimeError("closed"), asyncio.CancelledError()])
    async def test_unfinished_handshake_releases_every_subscription(self, replica, failure):
        manager = replica()
        websocket = _make_ws()
        websocket.send_json.side_effect = failure
        with pytest.raises(type(failure)):
            await manager.connect(websocket, "owner", "desktop")
        assert manager.get_connection_count() == 0
        assert not manager.get_connected_device_ids_for_user("owner")
        assert not await manager._redis_service.listening_devices()
        fresh = _make_ws()
        await manager.connect(fresh, "owner", "desktop")
        await self._pause(manager, fresh)

    @pytest.mark.asyncio
    async def test_close_while_delivering_a_command_forgets_the_unusable_socket(self, replica):
        manager, player = replica(), _make_ws()
        await manager.connect(player, "owner", "desktop")
        player.send_json.side_effect = WebSocketDisconnected("closed")
        with pytest.raises(RemoteControlError, match="not connected"):
            await manager.send_remote_control_command(
                user_id="owner", target_device_id="desktop", command="pause"
            )
        assert not manager.get_connected_device_ids_for_user("owner")
        assert not await manager._redis_service.listening_devices()

    @pytest.mark.asyncio
    async def test_old_tab_closing_on_another_worker_keeps_reconnected_player_online(self, replica):
        first, second, reader = replica(), replica(), replica()
        old = await first.connect(_make_ws(), "owner", "desktop")
        player = _make_ws()
        new = await second.connect(player, "owner", "desktop")
        await first.disconnect(old)
        await reader.start_presence()
        # Even a delayed disconnect for the previous socket must not clear the new one.
        await reader._on_presence_event({
            "event": "device_offline", "data": {"user_id": "owner", "device_id": "desktop"}
        })
        assert reader.get_connected_device_ids_for_user("owner") == {"desktop"}
        await self._pause(reader, player)
        await second.disconnect(new)
        await reader._reconcile_remote_presence()
        assert not reader.get_connected_device_ids_for_user("owner")

    @pytest.mark.asyncio
    async def test_same_client_id_does_not_cross_account_boundaries(self, replica):
        receiver, reader = replica(), replica()
        first, second = _make_ws(), _make_ws()
        one = await receiver.connect(first, "owner", "desktop")
        await receiver.connect(second, "other", "desktop")
        await reader.start_presence()
        assert reader.get_connected_device_ids_for_user("owner") == {"desktop"}
        assert reader.get_connected_device_ids_for_user("other") == {"desktop"}
        await self._pause(reader, first)
        await receiver.disconnect(one)
        with pytest.raises(RemoteControlError, match="not connected"):
            await reader.send_remote_control_command(
                user_id="owner", target_device_id="desktop", command="pause"
            )
        assert all(call.args[0]["event"] != "remote_control" for call in second.send_json.await_args_list)

    @pytest.mark.asyncio
    async def test_worker_without_local_sockets_sees_remote_player(self, replica):
        sender, reader = replica(), replica()
        await sender.connect(_make_ws(), "owner", "player")
        events = reader._redis_service
        with patch.object(events, "subscribe", wraps=events.subscribe) as subscribe:
            await reader.start_presence()
            await reader.start_presence()
            subscribe.assert_awaited_once_with("ws:presence", reader._on_presence_event)
        assert reader.get_connected_device_ids_for_user("owner") == {"player"}
        assert not reader.get_connected_device_ids_for_user("other")

    @pytest.mark.asyncio
    async def test_command_routes_to_other_replica(self, replica):
        sender, reader = replica(), replica()
        player = _make_ws()
        await sender.connect(player, "owner", "desktop")
        await self._pause(reader, player)

    @pytest.mark.asyncio
    async def test_control_log_separates_verified_origin_from_reply_address(self, replica, caplog):
        manager = replica()
        await manager.connect(_make_ws(), "owner", "desktop")
        with caplog.at_level(logging.INFO):
            await manager.send_remote_control_command(
                user_id="owner",
                target_device_id="desktop",
                command="previous",
                from_device_id="client-hint",
                source_device_id="phone",
                source_channel="android_media",
            )
        entries = [r for r in caplog.records if getattr(r, "command", None) == "previous"]
        assert len(entries) == 1
        record = entries[0]
        text = TextFormatter().format(record)
        assert "at=" in text
        assert "from=phone to=desktop via=android_media status=sent" in text
        assert "client-hint" not in text
        data = json.loads(JSONFormatter().format(record))
        assert data["source_device_id"] == "phone"
        assert data["target_device_id"] == "desktop"
        assert data["source_channel"] == "android_media"
        assert data["command"] == "previous"
        assert data["status"] == "sent"

    @pytest.mark.asyncio
    async def test_failed_control_log_excludes_payload_and_untrusted_identity(self, replica, caplog):
        manager = replica()
        with caplog.at_level(logging.INFO), pytest.raises(RemoteControlError):
            await manager.send_remote_control_command(
                user_id="owner",
                target_device_id="192.0.2.1",
                command="message",
                payload={"text": "private-message"},
                from_device_id="forged",
            )
        entries = [r for r in caplog.records if getattr(r, "command", None) == "message"]
        assert len(entries) == 1
        encoded = JSONFormatter().format(entries[0])
        assert "forged" not in encoded and "192.0.2.1" not in encoded
        assert "private-message" not in encoded
        data = json.loads(encoded)
        assert data["source_device_id"] == data["target_device_id"] == "unknown"
        assert data["status"] == "failed"

    @pytest.mark.asyncio
    @pytest.mark.parametrize("login", [None, "bound"])
    async def test_socket_log_requires_a_device_bound_login(self, replica, caplog, login):
        manager = replica()
        await manager.connect(_make_ws(), "owner", "desktop")
        sender = WebSocketConnection(_make_ws(), "owner", login or "query-id")
        sender.login_device = login
        with caplog.at_level(logging.INFO):
            await manager.handle_message(
                sender,
                {
                    "action": "remote_control",
                    "command": "previous",
                    "target_device_id": "desktop",
                    "source_channel": "admin",
                    "from_device_id": "pretend",
                },
            )
        record = next(r for r in caplog.records if getattr(r, "command", None) == "previous")
        assert record.source_channel == "websocket"
        assert record.source_device_id == (login or "unknown")

    @pytest.mark.asyncio
    async def test_command_to_unknown_device_raises(self, replica):
        with pytest.raises(RemoteControlError, match="not connected"):
            await replica().send_remote_control_command(
                user_id="u1", target_device_id="ghost-dev", command="pause"
            )

    @pytest.mark.asyncio
    async def test_local_command_takes_fast_path(self, replica):
        manager, player = replica(), _make_ws()
        await manager.connect(player, "owner", "desktop")
        with patch.object(manager._redis_service, "publish_device_command") as publish:
            await self._pause(manager, player)
            publish.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_admin_control_cannot_be_forged_in_client_payload(self, replica):
        mgr = replica()
        ws = _make_ws()
        conn = await mgr.connect(ws, user_id="owner", device_id="player")
        try:
            for actor, command, allowed in [
                ("owner", "pause", False),
                ("admin", "pause", True),
                ("admin", "resume", True),
                ("admin", "stop", True),
                ("admin", "message", True),
                ("admin", "next", False),
            ]:
                await mgr.send_remote_control_command(
                    user_id="owner",
                    target_device_id="player",
                    command=command,
                    actor_user_id=actor,
                    payload={"admin_control": True, "text": "Test"},
                )
                envelope = ws.send_json.call_args.args[0]["data"]
                assert envelope.get("admin_control", False) is allowed
                assert "admin_control" not in envelope["payload"]
        finally:
            await mgr.disconnect(conn)

    @pytest.mark.asyncio
    async def test_presence_mirror_includes_remote_devices(self, replica):
        """A presence event from another replica surfaces in the accessors."""
        mgr = replica()

        await mgr._on_presence_event(
            {
                "event": "device_online",
                "data": {"device_id": "remote-dev", "user_id": "u1"},
            }
        )

        assert "remote-dev" in mgr.get_connected_device_ids_for_user("u1")
        assert "remote-dev" in mgr.get_all_connected_device_ids()
        assert "u1" in mgr.get_online_user_ids()
        sessions = mgr.get_active_device_sessions("u1")
        assert any(s["device_id"] == "remote-dev" for s in sessions)

        # Going offline clears it from the mirror.
        await mgr._on_presence_event(
            {
                "event": "device_offline",
                "data": {"device_id": "remote-dev", "user_id": "u1"},
            }
        )
        assert "remote-dev" not in mgr.get_all_connected_device_ids()


# ---------------------------------------------------------------------------
# Device status handling
# ---------------------------------------------------------------------------

class TestDeviceStatusHandling:
    @pytest.mark.asyncio
    async def test_handle_device_status(self):
        with patch("streamarr.infrastructure.messaging.websocket.get_redis_event_service") as mock_redis:
            mock_svc = MagicMock()
            mock_svc.subscribe = AsyncMock()
            mock_svc.unsubscribe = AsyncMock()
            mock_redis.return_value = mock_svc

            mgr = WebSocketManager()
            ws = _make_ws()
            conn = await mgr.connect(ws, user_id="u1", device_id="d1")

            cb = AsyncMock()
            set_device_status_callback(cb)

            await mgr.handle_message(
                conn,
                {
                    "action": "device_status",
                    "device_id": "another",
                    "_source": "not-the-real-tab",
                    "is_playing": True,
                    "position": 42,
                    "volume": 0.73,
                },
            )

            cb.assert_awaited_once()
            args = cb.call_args[0]
            assert args[0] == "u1"  # user_id
            assert args[1] == "d1"  # device_id
            assert args[2]["volume"] == 0.73
            assert args[2]["_source"] == conn.connection_id.split(":")[-1]

            chapter = "7e345eee-09cb-42dd-901a-7f113e6f67d0"
            for kind, source, expected in (
                ("audiobook", chapter, chapter),
                ("audiobook", "../other", None),
                ("audio", chapter, None),
            ):
                await mgr.handle_message(conn, {
                    "action": "device_status",
                    "media_type": kind,
                    "media_source_id": source,
                })
                assert cb.call_args.args[2].get("media_source_id") == expected

            # Clean up
            set_device_status_callback(None)
            await mgr.disconnect(conn)

    @pytest.mark.asyncio
    async def test_handle_device_status_missing_id(self):
        with patch("streamarr.infrastructure.messaging.websocket.get_redis_event_service") as mock_redis:
            mock_svc = MagicMock()
            mock_svc.subscribe = AsyncMock()
            mock_svc.unsubscribe = AsyncMock()
            mock_redis.return_value = mock_svc

            mgr = WebSocketManager()
            ws = _make_ws()
            conn = await mgr.connect(ws, user_id="u1")
            # No device_id on connection or message
            conn.device_id = None

            await mgr.handle_message(conn, {"action": "device_status"})

            calls = ws.send_json.call_args_list
            error_found = any(c[0][0].get("event") == "error" for c in calls)
            assert error_found

            await mgr.disconnect(conn)


@pytest.mark.asyncio
async def test_device_queue_reaches_music_receiver_with_validated_positions():
    from streamarr.infrastructure.messaging.websocket import RemoteControlError

    with patch(
        "streamarr.infrastructure.messaging.websocket.get_redis_event_service",
        return_value=AsyncMock(),
    ):
        manager = WebSocketManager()
        ws = _make_ws()
        conn = await manager.connect(ws, user_id="music-owner", device_id="desktop")
        item = {
            "media_guid": "12d7742c-7c05-4d67-816a-a7e3b372d325",
            "media_type": "music",
        }
        data = {"items": [item], "start_index": 0, "start_position_seconds": 56}
        await manager.send_remote_control_command(
            user_id="music-owner",
            target_device_id="desktop",
            command="play_queue",
            payload={**data, "from_device_id": "untrusted", "admin_control": True},
            from_device_id="phone",
        )
        envelope = ws.send_json.call_args[0][0]["data"]
        assert envelope["command"] == "play_queue"
        assert envelope["from_device_id"] == "phone"
        assert envelope["payload"] == data
        for invalid in [
            {"items": []},
            {"items": [{"media_guid": "bad"}]},
            {"start_index": 1},
        ]:
            with pytest.raises(RemoteControlError):
                manager._sanitize_remote_control_payload(
                    "play_queue", {**data, **invalid}
                )
        await manager.disconnect(conn)


def test_audio_replacement_requires_a_concrete_video_and_immediate_playback():
    from streamarr.infrastructure.messaging.websocket import RemoteControlError

    sanitize = WebSocketManager()._sanitize_remote_control_payload
    video = "0bbd1bb3-bcbf-4d8c-a882-d09a6ccf0b74"
    data = {"item_ids": ["one"], "replace_media_id": video, "media_type": "audio"}
    assert sanitize("play_command", data)["replace_media_id"] == video
    for opts in ({"play_command": "play_next"}, {"media_type": "movie"}):
        assert "replace_media_id" not in sanitize("play_command", data | opts)
    with pytest.raises(RemoteControlError, match="replace_media_id"):
        sanitize("play_command", data | {"replace_media_id": "*"})


def test_remote_command_options_are_scoped_to_playlist():
    from streamarr.infrastructure.messaging.websocket import RemoteControlError

    manager = WebSocketManager()
    data = {"item_ids": ["one"], "start_position_seconds": -1, "audio_stream_index": 2,
            "subtitle_stream_index": -1, "title": "not a playlist option"}
    assert manager._sanitize_remote_control_payload("play_command", data) == {
        "item_ids": ["one"], "play_command": "play_now", "start_position_seconds": 0,
        "audio_stream_index": 2,
    }
    assert manager._sanitize_remote_control_payload("pause", data) == {}
    with pytest.raises(RemoteControlError):
        manager._sanitize_remote_control_payload("play_command", {**data, "start_index": 1})


@pytest.mark.asyncio
async def test_drain_handles_failed_close_and_duplicate_disconnect():
    events = AsyncMock()
    with patch("streamarr.infrastructure.messaging.websocket.get_redis_event_service", return_value=events):
        manager = WebSocketManager()
        first, second = _make_ws(), _make_ws()
        first.close.side_effect = RuntimeError("already closed")
        conn = await manager.connect(first, user_id="u1", device_id="d1")
        await manager.connect(second, user_id="u1", device_id="d1")
        events.publish_device_presence.reset_mock()
        await manager.drain()
        await manager.disconnect(conn)
        second.close.assert_awaited_once_with(code=1001)
        assert manager.get_connection_count() == 0
        events.publish_device_presence.assert_awaited_once()


@pytest.mark.asyncio
async def test_unknown_actions_share_one_metric_label():
    with patch("streamarr.infrastructure.messaging.websocket.get_redis_event_service"):
        manager = WebSocketManager()
    connection = MagicMock(send_event=AsyncMock())
    with patch("streamarr.infrastructure.messaging.websocket.record_websocket_message") as record:
        for message in ([], {"action": []}, {"action": "custom-value"}):
            await manager.handle_message(connection, message)
            record.assert_called_once_with("unknown")
            record.reset_mock()
    assert connection.send_event.await_count == 3


@pytest.mark.asyncio
async def test_client_subscriptions_respect_channel_ownership():
    with patch("streamarr.infrastructure.messaging.websocket.get_redis_event_service"):
        manager = WebSocketManager()
    manager.subscribe = AsyncMock()
    manager.unsubscribe = AsyncMock()
    manager._is_party_member = AsyncMock(return_value=False)
    connection = MagicMock(user_id="me", send_event=AsyncMock())

    async def send(action, kind, identifier):
        await manager.handle_message(connection, {
            "action": action, "resource_type": kind, "resource_id": identifier,
        })

    for kind in ("user", "download", "library", "party", "admin", []):
        await send("subscribe", kind, "other")
    await send("subscribe", "media", True)
    assert connection.send_event.await_count == 7
    await send("subscribe", "download", "me")
    manager.subscribe.assert_awaited_once_with(connection, "download", "me")
    for kind in ("admin", "user", "download"):
        await send("unsubscribe", kind, "me")
    manager.unsubscribe.assert_awaited_once_with(connection, "download", "me")


async def test_media_item_channel_checks_access_and_forwards_availability(db_session, test_user):
    from contextlib import asynccontextmanager

    from streamarr.modules.media.models.media import MediaItem, MediaType

    @asynccontextmanager
    async def session():
        yield db_session

    test_user.parental_max_age = 12
    item = MediaItem(title="Test", media_type=MediaType.MOVIES)
    db_session.add(item)
    await db_session.flush()
    redis = AsyncMock()
    with (
        patch("streamarr.infrastructure.messaging.websocket.get_redis_event_service", return_value=redis),
        patch("streamarr.core.database.sessionmanager.session", session),
    ):
        manager = WebSocketManager()
        socket = _make_ws()
        conn = await manager.connect(socket, user_id=str(test_user.guid))
        message = {"action": "subscribe", "resource_type": "media_item", "resource_id": str(item.guid)}
        channel = f"media_item:{item.guid}"
        await manager.handle_message(conn, {**message, "resource_id": "bad-id"})
        assert socket.send_json.await_args.args[0]["event"] == "error"
        await manager.handle_message(conn, message)
        assert channel not in conn.subscriptions
        item.min_age = 6
        await db_session.flush()
        await manager.handle_message(conn, message)
        await manager.handle_message(conn, message)
        assert [c.args[0] for c in redis.subscribe.await_args_list].count(channel) == 1
        await conn._handlers[channel]({"event": "media_available", "data": {"media_item_id": str(item.guid)}})
        assert socket.send_json.await_args.args[0]["event"] == "media_available"
        await manager.handle_message(conn, {**message, "action": "unsubscribe"})
        assert channel not in conn.subscriptions
        await manager.disconnect(conn)


@pytest.mark.asyncio
async def test_party_socket_rechecks_membership_and_new_title(db_session, test_user, test_user2):
    from contextlib import asynccontextmanager

    from streamarr.modules.media.models.media import MediaItem, MediaType
    from streamarr.modules.watchparty.schemas.party import (
        WatchPartyCreate,
        WatchPartyUpdate,
    )
    from streamarr.modules.watchparty.services.party import WatchPartyService

    @asynccontextmanager
    async def session():
        yield db_session

    test_user2.parental_max_age = 12
    title = MediaItem(title="Restricted", media_type=MediaType.MOVIES, min_age=18)
    db_session.add(title)
    service = WatchPartyService(db_session)
    party = await service.create_session(test_user.guid, WatchPartyCreate())
    uid, pid = str(test_user2.guid), str(party.guid)
    with (
        patch("streamarr.infrastructure.messaging.websocket.get_redis_event_service", return_value=AsyncMock()),
        patch("streamarr.core.database.sessionmanager.session", session),
    ):
        manager = WebSocketManager()
        socket = _make_ws()
        conn = await manager.connect(socket, user_id=uid)
        message = {"action": "subscribe", "resource_type": "party", "resource_id": pid}
        channel = f"party:{pid}"
        await manager.handle_message(conn, message)
        assert channel not in conn.subscriptions
        await service.join_session(test_user2.guid, party_id=party.guid)
        await manager.handle_message(conn, message)
        assert channel in conn.subscriptions
        assert not await manager._can_control_party(uid, pid)
        await service.update_session(party.guid, test_user.guid, WatchPartyUpdate(allow_control=True))
        assert await manager._can_control_party(uid, pid)
        await conn._handlers[channel]({"event": "party_sync", "data": {"party_id": pid}})
        assert socket.send_json.await_args.args[0]["event"] == "party_sync"

        await service.update_session(party.guid, test_user.guid, WatchPartyUpdate(media_id=title.guid))
        await conn._handlers[channel]({
            "event": "party_media_changed",
            "data": {"party_id": pid, "media_id": str(title.guid), "media_title": title.title},
        })
        result = socket.send_json.await_args.args[0]
        assert result["event"] == "party_access_lost"
        assert result["data"] == {"party_id": pid}
        assert channel not in conn.subscriptions
        assert not await manager._can_control_party(uid, pid)
        await manager.handle_message(conn, message)
        assert channel not in conn.subscriptions
        await manager.disconnect(conn)


@pytest.mark.parametrize(("command", "payload"), [
    ("playback_options", {"audio_track": 0, "subtitle_track": -1}),
    ("playback_options", {"shuffle": False, "repeat": "all", "sleep_minutes": 5}),
    ("receive_playback", {"media_guid": "92c85cbd-9227-4e51-9dea-b01f110ea871", "source_device_id": "desktop"}),
    ("play_game", {"media_guid": "92c85cbd-9227-4e51-9dea-b01f110ea871"}),
    ("play_game", {"media_guid": "92c85cbd-9227-4e51-9dea-b01f110ea871", "resolution": "2560x1440",
                   "replace_media_id": "62c85cbd-9227-4e51-9dea-b01f110ea871"}),
    ("park_game", {"media_guid": "92c85cbd-9227-4e51-9dea-b01f110ea871", "session_id": "active"}),
    ("game_media", {"media_guid": "92c85cbd-9227-4e51-9dea-b01f110ea871", "session_id": "active", "action": "volume", "level": 0.25}),
])
def test_player_controls_have_one_validated_wire_format(command, payload):
    from streamarr.infrastructure.messaging.websocket import RemoteControlError

    manager = WebSocketManager()
    assert command in manager._VALID_RC_COMMANDS
    assert manager._sanitize_remote_control_payload(command, payload) == payload
    with pytest.raises(RemoteControlError):
        manager._sanitize_remote_control_payload(command, {**payload, "admin_control": True})


@pytest.mark.parametrize(("command", "payload"), [
    ("playback_options", {"audio_track": True}),
    ("playback_options", {"subtitle_track": -2}),
    ("playback_options", {"shuffle": True, "audio_track": 1}),
    ("playback_options", {"sleep_minutes": -1}),
    ("play_game", {}),
    ("play_game", {"media_guid": "92c85cbd-9227-4e51-9dea-b01f110ea871", "resolution": "4K"}),
    ("park_game", {"session_id": "active"}),
    ("game_media", {"media_guid": "92c85cbd-9227-4e51-9dea-b01f110ea871", "session_id": "active", "action": "seek"}),
])
def test_incomplete_or_conflicting_player_commands_are_rejected(command, payload):
    from streamarr.infrastructure.messaging.websocket import RemoteControlError

    with pytest.raises(RemoteControlError):
        WebSocketManager()._sanitize_remote_control_payload(command, payload)
