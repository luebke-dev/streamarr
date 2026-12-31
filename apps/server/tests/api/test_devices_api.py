"""Tests for devices API endpoints (/api/devices/*)."""

import json
import logging
import uuid
from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest
from httpx import AsyncClient
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.infrastructure.messaging import websocket
from streamarr.modules.auth.security.jwt_handler import jwt_handler
from streamarr.modules.devices.services import sessions as player_sessions
from streamarr.modules.media.models.media import (
    AvailabilityStatus,
    MediaFile,
    MediaItem,
    MediaType,
)
from streamarr.runtime.models import ActivityLog, Device, User


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
async def _create_device(db_session: AsyncSession, user: User, device_id: str = "dev-001") -> Device:
    device = Device(
        guid=uuid.uuid4(),
        user_id=user.guid,
        device_id=device_id,
        name=f"Test Device {device_id}",
        browser="Chrome",
        platform="Linux",
        is_active=True,
        is_trusted=False,
    )
    db_session.add(device)
    await db_session.commit()
    await db_session.refresh(device)
    return device


async def _command_origins(db_session, device):
    rows = await db_session.scalars(
        select(ActivityLog.extra_data).where(
            ActivityLog.event_type == "session.command",
            ActivityLog.entity_guid == device.guid,
        )
    )
    return [json.loads(data)["origin"] for data in rows]


async def _create_media_item(db_session: AsyncSession, title: str = "Offline Movie"):
    item = MediaItem(
        guid=uuid.uuid4(),
        title=title,
        media_type=MediaType.MOVIES,
        availability_status=AvailabilityStatus.AVAILABLE,
    )
    db_session.add(item)
    await db_session.commit()
    await db_session.refresh(item)
    return item


async def _create_media_file(
    db_session: AsyncSession,
    media_item: MediaItem,
    file_name: str = "Offline.Movie.mkv",
) -> MediaFile:
    media_file = MediaFile(
        guid=uuid.uuid4(),
        media_item_guid=media_item.guid,
        file_path=f"/library/{file_name}",
        file_name=file_name,
        file_size=123456,
        format="mkv",
    )
    db_session.add(media_file)
    await db_session.commit()
    await db_session.refresh(media_file)
    return media_file


class _FakeRemoteControlManager:
    def __init__(
        self,
        *,
        fail: Exception | None = None,
        active_sessions: list[dict] | None = None,
    ):
        self.fail = fail
        self.calls = []
        self.active_sessions = active_sessions or []

    async def send_remote_control_command(self, **kwargs):
        self.calls.append(kwargs)
        if self.fail:
            raise self.fail
        return {
            "target_device_id": kwargs["target_device_id"],
            "command": kwargs["command"],
            "status": "sent",
            "timestamp": "2026-05-11T00:00:00+00:00",
        }

    def get_active_device_sessions(self, user_id: str | None = None):
        if user_id:
            return [
                session
                for session in self.active_sessions
                if session["user_id"] == user_id
            ]
        return self.active_sessions

    def get_connected_device_ids_for_user(self, user_id: str):
        return {
            session["device_id"]
            for session in self.active_sessions
            if session["user_id"] == user_id
        }


# ---------------------------------------------------------------------------
# GET /api/devices/me
# ---------------------------------------------------------------------------
class TestMyDevices:
    async def test_list_my_devices_empty(self, client: AsyncClient, user_headers):
        resp = await client.get("/api/devices/me", headers=user_headers)
        assert resp.status_code == 200
        data = resp.json()
        assert data["items"] == []
        assert data["total"] == 0

    async def test_list_my_devices(self, client: AsyncClient, db_session, test_user, user_headers):
        await _create_device(db_session, test_user, "dev-001")
        await _create_device(db_session, test_user, "dev-002")

        resp = await client.get("/api/devices/me", headers=user_headers)
        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] == 2
        assert len(data["items"]) == 2

    async def test_list_my_devices_unauthenticated(self, client: AsyncClient):
        resp = await client.get("/api/devices/me")
        assert resp.status_code in (401, 403)


# ---------------------------------------------------------------------------
# GET /api/devices/me/{device_guid}
# ---------------------------------------------------------------------------
class TestGetMyDevice:
    async def test_get_my_device(self, client: AsyncClient, db_session, test_user, user_headers):
        device = await _create_device(db_session, test_user)

        resp = await client.get(f"/api/devices/me/{device.guid}", headers=user_headers)
        assert resp.status_code == 200
        assert resp.json()["device_id"] == "dev-001"

    async def test_get_other_users_device(self, client: AsyncClient, db_session, test_superuser, user_headers):
        device = await _create_device(db_session, test_superuser)

        resp = await client.get(f"/api/devices/me/{device.guid}", headers=user_headers)
        assert resp.status_code == 404

    async def test_get_device_not_found(self, client: AsyncClient, user_headers):
        fake = uuid.uuid4()
        resp = await client.get(f"/api/devices/me/{fake}", headers=user_headers)
        assert resp.status_code == 404


# ---------------------------------------------------------------------------
# PUT /api/devices/me/{device_guid}
# ---------------------------------------------------------------------------
class TestUpdateMyDevice:
    async def test_update_my_device_name(self, client: AsyncClient, db_session, test_user, user_headers):
        device = await _create_device(db_session, test_user)

        resp = await client.put(
            f"/api/devices/me/{device.guid}",
            json={"name": "My Living Room"},
            headers=user_headers,
        )
        assert resp.status_code == 200
        assert resp.json()["name"] == "My Living Room"

    async def test_update_other_users_device(self, client: AsyncClient, db_session, test_superuser, user_headers):
        device = await _create_device(db_session, test_superuser)

        resp = await client.put(
            f"/api/devices/me/{device.guid}",
            json={"name": "Hacked"},
            headers=user_headers,
        )
        assert resp.status_code == 404


# ---------------------------------------------------------------------------
# DELETE /api/devices/me/{device_guid}
# ---------------------------------------------------------------------------
class TestDeleteMyDevice:
    async def test_delete_my_device(self, client: AsyncClient, db_session, test_user, user_headers):
        device = await _create_device(db_session, test_user)

        resp = await client.delete(f"/api/devices/me/{device.guid}", headers=user_headers)
        assert resp.status_code == 204

    async def test_delete_other_users_device(self, client: AsyncClient, db_session, test_superuser, user_headers):
        device = await _create_device(db_session, test_superuser)

        resp = await client.delete(f"/api/devices/me/{device.guid}", headers=user_headers)
        assert resp.status_code == 404


class TestDeviceCapabilities:
    async def test_get_default_capabilities(
        self, client: AsyncClient, db_session, test_user, user_headers
    ):
        device = await _create_device(db_session, test_user, "cap-device")

        resp = await client.get(
            f"/api/devices/me/{device.guid}/capabilities", headers=user_headers
        )

        assert resp.status_code == 200
        data = resp.json()
        assert data["device_id"] == "cap-device"
        assert data["supported_commands"] == []
        assert data["supports_media_control"] is True

    async def test_update_capabilities(
        self, client: AsyncClient, db_session, test_user, user_headers
    ):
        device = await _create_device(db_session, test_user, "cap-device")

        resp = await client.put(
            f"/api/devices/me/{device.guid}/capabilities",
            headers=user_headers,
            json={
                "supported_commands": ["play", "pause", "message"],
                "supports_display_message": True,
                "supports_play_queue": True,
                "app_name": "streamarr-web",
                "app_version": "1.0.0",
            },
        )

        assert resp.status_code == 200
        data = resp.json()
        assert data["supported_commands"] == ["play", "pause", "message"]
        assert data["supports_display_message"] is True
        assert data["supports_play_queue"] is True

        await db_session.refresh(device)
        assert device.device_info["capabilities"]["app_name"] == "streamarr-web"

        log_result = await db_session.execute(
            select(ActivityLog).where(ActivityLog.event_type == "session.capabilities")
        )
        log_entry = log_result.scalar_one()
        assert log_entry.entity_guid == device.guid
        assert "streamarr-web" in log_entry.extra_data

    async def test_update_other_users_capabilities_hidden(
        self, client: AsyncClient, db_session, test_superuser, user_headers
    ):
        device = await _create_device(db_session, test_superuser, "admin-device")

        resp = await client.put(
            f"/api/devices/me/{device.guid}/capabilities",
            headers=user_headers,
            json={"supports_play_queue": True},
        )

        assert resp.status_code == 404


class TestDeviceCommands:
    async def test_send_command_to_owned_device(
        self, client: AsyncClient, db_session, test_user, user_headers, monkeypatch
    ):

        device = await _create_device(db_session, test_user, "living-room")
        manager = _FakeRemoteControlManager()
        monkeypatch.setattr(websocket, "get_websocket_manager", lambda: manager)

        resp = await client.post(
            f"/api/devices/{device.guid}/commands",
            json={"command": "pause", "payload": {}},
            headers=user_headers,
        )

        assert resp.status_code == 200
        data = resp.json()
        assert data["target_device_id"] == "living-room"
        assert data["command"] == "pause"
        assert data["status"] == "sent"
        assert manager.calls[0]["user_id"] == str(test_user.guid)
        assert manager.calls[0]["target_device_id"] == "living-room"

    async def test_send_command_by_device_id(
        self, client: AsyncClient, db_session, test_user, user_headers, monkeypatch
    ):

        await _create_device(db_session, test_user, "living-room")
        manager = _FakeRemoteControlManager()
        monkeypatch.setattr(websocket, "get_websocket_manager", lambda: manager)

        resp = await client.post(
            "/api/devices/by-id/living-room/commands",
            json={"command": "pause", "payload": {}},
            headers=user_headers,
        )

        assert resp.status_code == 200
        assert resp.json()["target_device_id"] == "living-room"
        assert manager.calls[0]["target_device_id"] == "living-room"

    @pytest.mark.parametrize(
        ("platform", "control", "channel"),
        [
            ("Android", "android-media", "android_media"),
            ("Android", "", "remote"),
            ("Linux", "android-media", "remote"),
        ],
    )
    async def test_command_history_uses_the_login_device_not_the_sender_hint(
        self,
        client,
        db_session,
        test_user,
        user_headers,
        monkeypatch,
        caplog,
        platform,
        control,
        channel,
    ):
        from streamarr.modules.auth.security.dependencies import get_current_user
        from streamarr.runtime.api import app

        # Exercise the production device binding, omitted by the generic test login.
        monkeypatch.delitem(app.dependency_overrides, get_current_user)
        notify = AsyncMock(return_value=[])
        monkeypatch.setattr(
            "streamarr.modules.admin.services.activity_log.NotificationDispatchService.dispatch_event",
            notify,
        )
        sender = await _create_device(db_session, test_user, "private-device-id")
        sender.session_id = uuid.uuid4()
        sender.platform = platform
        sender.name = "My phone"
        target = await _create_device(db_session, test_user, "living-room")
        token = jwt_handler.create_access_token(
            {
                "sub": str(test_user.guid),
                "device_id": sender.device_id,
                "device_session": str(sender.session_id),
            }
        )
        manager = websocket.WebSocketManager()
        socket = AsyncMock()
        receiver = websocket.WebSocketConnection(socket, str(test_user.guid), target.device_id)
        manager._connections[receiver.connection_id] = receiver
        monkeypatch.setattr(websocket, "get_websocket_manager", lambda: manager)
        caplog.set_level(logging.INFO, logger=websocket.__name__)
        response = await client.post(
            "/api/devices/by-id/living-room/commands",
            headers={
                "Authorization": f"Bearer {token}",
                "X-Streamarr-Control": control,
            },
            json={"command": "previous", "from_device_id": "unverified"},
        )
        assert response.status_code == 200
        history = await client.get(
            f"/api/devices/{target.guid}/commands", headers=user_headers
        )
        data = json.loads(history.json()["items"][0]["extra_data"])
        assert socket.send_json.await_args.args[0]["data"]["command"] == "previous"
        records = [r for r in caplog.records if getattr(r, "command", None) == "previous"]
        assert len(records) == 1
        assert records[0].source_channel == channel
        assert records[0].source_device_id == sender.device_id
        assert records[0].target_device_id == target.device_id
        assert records[0].status == "sent"
        assert "unverified" not in records[0].getMessage()
        assert data["origin"] == {
            "channel": channel,
            "device_guid": str(sender.guid),
            "name": "My phone",
        }
        assert data["payload"] == {}
        assert "origin" not in notify.await_args.args[1]["extra_data"]
        assert notify.await_args.args[1]["extra_data"]["command"] == "previous"
        assert sender.device_id not in str(data)
        assert "unverified" not in str(data)

    @pytest.mark.parametrize("command", ["stop", "pause"])
    async def test_continue_command_cannot_interrupt_a_changed_title(
        self, client, db_session, test_user, user_headers, monkeypatch, command
    ):
        device = await _create_device(db_session, test_user, "tv")
        media = await _create_media_item(db_session)
        device.current_media_guid = media.guid
        device.is_playing = True
        await db_session.commit()
        manager = _FakeRemoteControlManager()
        monkeypatch.setattr(websocket, "get_websocket_manager", lambda: manager)

        async def send(expected):
            return await client.post(
                "/api/devices/by-id/tv/commands",
                json={
                    "command": command,
                    "payload": {"expected_media_guid": str(expected)},
                },
                headers=user_headers,
            )

        assert (await send(uuid.uuid4())).status_code == 409
        assert not manager.calls
        assert (await send(media.guid)).status_code == 200
        assert manager.calls[0]["payload"] == {"expected_media_guid": str(media.guid)}
        device.is_playing = False
        await db_session.commit()
        assert (await send(media.guid)).status_code == 409
        assert len(manager.calls) == 1

    async def test_send_command_by_device_id_hides_other_users_device(
        self, client: AsyncClient, db_session, test_superuser, user_headers, monkeypatch
    ):

        await _create_device(db_session, test_superuser, "admin-device")
        manager = _FakeRemoteControlManager()
        monkeypatch.setattr(websocket, "get_websocket_manager", lambda: manager)

        resp = await client.post(
            "/api/devices/by-id/admin-device/commands",
            json={"command": "pause", "payload": {}},
            headers=user_headers,
        )

        assert resp.status_code == 404
        assert manager.calls == []

    async def test_send_session_message_by_device_id(
        self, client: AsyncClient, db_session, test_user, user_headers, monkeypatch
    ):

        await _create_device(db_session, test_user, "living-room")
        manager = _FakeRemoteControlManager()
        monkeypatch.setattr(websocket, "get_websocket_manager", lambda: manager)

        resp = await client.post(
            "/api/devices/by-id/living-room/message",
            json={
                "title": "Heads up",
                "text": "Playback will pause soon",
                "timeout_seconds": 15,
                "from_device_id": "phone",
            },
            headers=user_headers,
        )

        assert resp.status_code == 200
        assert resp.json()["command"] == "message"
        assert manager.calls[0]["target_device_id"] == "living-room"
        assert manager.calls[0]["command"] == "message"
        assert manager.calls[0]["payload"] == {
            "title": "Heads up",
            "text": "Playback will pause soon",
            "timeout_seconds": 15,
        }
        assert manager.calls[0]["from_device_id"] == "phone"

    async def test_send_session_message_by_device_id_hides_other_users_device(
        self, client: AsyncClient, db_session, test_superuser, user_headers, monkeypatch
    ):

        await _create_device(db_session, test_superuser, "admin-device")
        manager = _FakeRemoteControlManager()
        monkeypatch.setattr(websocket, "get_websocket_manager", lambda: manager)

        resp = await client.post(
            "/api/devices/by-id/admin-device/message",
            json={"text": "Hello"},
            headers=user_headers,
        )

        assert resp.status_code == 404
        assert manager.calls == []

    async def test_send_session_play_media_by_device_id(
        self, client: AsyncClient, db_session, test_user, user_headers, monkeypatch
    ):

        await _create_device(db_session, test_user, "living-room")
        manager = _FakeRemoteControlManager()
        monkeypatch.setattr(websocket, "get_websocket_manager", lambda: manager)
        media_guid = uuid.uuid4()
        file_guid = uuid.uuid4()

        resp = await client.post(
            "/api/devices/by-id/living-room/play-media",
            json={
                "media_guid": str(media_guid),
                "media_type": "movie",
                "media_title": "Session Movie",
                "file_guid": str(file_guid),
                "from_device_id": "phone",
            },
            headers=user_headers,
        )

        assert resp.status_code == 200
        assert resp.json()["command"] == "play_media"
        assert manager.calls[0]["target_device_id"] == "living-room"
        assert manager.calls[0]["command"] == "play_media"
        assert manager.calls[0]["payload"] == {
            "media_guid": str(media_guid),
            "media_type": "movie",
            "media_title": "Session Movie",
            "file_guid": str(file_guid),
        }
        assert manager.calls[0]["from_device_id"] == "phone"

    async def test_send_session_play_media_by_device_id_hides_other_users_device(
        self, client: AsyncClient, db_session, test_superuser, user_headers, monkeypatch
    ):

        await _create_device(db_session, test_superuser, "admin-device")
        manager = _FakeRemoteControlManager()
        monkeypatch.setattr(websocket, "get_websocket_manager", lambda: manager)

        resp = await client.post(
            "/api/devices/by-id/admin-device/play-media",
            json={"media_guid": str(uuid.uuid4())},
            headers=user_headers,
        )

        assert resp.status_code == 404
        assert manager.calls == []

    async def test_send_session_play_queue_by_device_id(
        self, client: AsyncClient, db_session, test_user, user_headers, monkeypatch
    ):

        await _create_device(db_session, test_user, "living-room")
        manager = _FakeRemoteControlManager()
        monkeypatch.setattr(websocket, "get_websocket_manager", lambda: manager)
        first_guid = uuid.uuid4()
        second_guid = uuid.uuid4()

        resp = await client.post(
            "/api/devices/by-id/living-room/play-queue",
            json={
                "items": [
                    {
                        "media_guid": str(first_guid),
                        "media_type": "movie",
                        "media_title": "First",
                    },
                    {
                        "media_guid": str(second_guid),
                        "media_type": "movie",
                        "media_title": "Second",
                    },
                ],
                "start_index": 1,
                "start_position_seconds": 42,
                "from_device_id": "phone",
            },
            headers=user_headers,
        )

        assert resp.status_code == 200
        assert resp.json()["command"] == "play_queue"
        assert manager.calls[0]["target_device_id"] == "living-room"
        assert manager.calls[0]["command"] == "play_queue"
        assert manager.calls[0]["payload"]["start_index"] == 1
        assert manager.calls[0]["payload"]["start_position_seconds"] == 42
        assert manager.calls[0]["payload"]["items"][1]["media_guid"] == str(second_guid)
        assert manager.calls[0]["from_device_id"] == "phone"

    async def test_send_session_play_queue_rejects_out_of_range_start(
        self, client: AsyncClient, db_session, test_user, user_headers, monkeypatch
    ):

        await _create_device(db_session, test_user, "living-room")
        manager = _FakeRemoteControlManager()
        monkeypatch.setattr(websocket, "get_websocket_manager", lambda: manager)

        resp = await client.post(
            "/api/devices/by-id/living-room/play-queue",
            json={
                "items": [{"media_guid": str(uuid.uuid4())}],
                "start_index": 1,
            },
            headers=user_headers,
        )

        assert resp.status_code == 422
        assert manager.calls == []

    async def test_send_confirmed_music_replacement_by_device_id(
        self, client: AsyncClient, db_session, test_user, user_headers, monkeypatch
    ):
        await _create_device(db_session, test_user, "living-room")
        manager = _FakeRemoteControlManager()
        monkeypatch.setattr(websocket, "get_websocket_manager", lambda: manager)
        endpoint = "/api/devices/by-id/living-room/playing"
        data = {
            "item_ids": [str(uuid.uuid4())],
            "media_type": "audio",
            "play_command": "play_now",
            "replace_media_id": str(uuid.uuid4()),
            "music": {"order": [0], "repeat": "all", "local_only": True},
        }
        response = await client.post(endpoint, json=data, headers=user_headers)
        assert response.status_code == 200
        assert manager.calls[0]["payload"] == data
        assert websocket.WebSocketManager()._playlist_payload(data) == data
        malformed = data | {"music": {"order": [1]}}
        with pytest.raises(websocket.RemoteControlError):
            websocket.WebSocketManager()._playlist_payload(malformed)
        invalid_music = await client.post(endpoint, json=malformed, headers=user_headers)
        assert invalid_music.status_code == 422
        invalid = await client.post(endpoint, json=data | {"replace_media_id": "*"}, headers=user_headers)
        assert invalid.status_code == 422
        assert len(manager.calls) == 1

    async def test_send_session_play_command_by_device_id(
        self, client: AsyncClient, db_session, test_user, user_headers, monkeypatch
    ):

        await _create_device(db_session, test_user, "living-room")
        manager = _FakeRemoteControlManager()
        monkeypatch.setattr(websocket, "get_websocket_manager", lambda: manager)
        first_guid = uuid.uuid4()
        second_guid = uuid.uuid4()

        resp = await client.post(
            "/api/devices/by-id/living-room/playing",
            json={
                "item_ids": [str(first_guid), str(second_guid)],
                "play_command": "play_next",
                "media_type": "audio",
                "start_index": 1,
                "start_position_ticks": 420_000_000,
                "media_source_id": "source-1",
                "audio_stream_index": 2,
                "subtitle_stream_index": 3,
                "from_device_id": "phone",
            },
            headers=user_headers,
        )

        assert resp.status_code == 200
        assert resp.json()["command"] == "play_command"
        assert manager.calls[0]["target_device_id"] == "living-room"
        assert manager.calls[0]["command"] == "play_command"
        assert manager.calls[0]["payload"] == {
            "item_ids": [str(first_guid), str(second_guid)],
            "play_command": "play_next",
            "media_type": "audio",
            "start_position_seconds": 42,
            "start_position_ticks": 420_000_000,
            "media_source_id": "source-1",
            "audio_stream_index": 2,
            "subtitle_stream_index": 3,
            "start_index": 1,
        }
        assert manager.calls[0]["from_device_id"] == "phone"

    async def test_send_session_play_command_rejects_out_of_range_start(
        self, client: AsyncClient, db_session, test_user, user_headers, monkeypatch
    ):

        await _create_device(db_session, test_user, "living-room")
        manager = _FakeRemoteControlManager()
        monkeypatch.setattr(websocket, "get_websocket_manager", lambda: manager)

        resp = await client.post(
            "/api/devices/by-id/living-room/playing",
            json={
                "item_ids": [str(uuid.uuid4())],
                "play_command": "play_now",
                "start_index": 1,
            },
            headers=user_headers,
        )

        assert resp.status_code == 422
        assert manager.calls == []

    async def test_send_command_to_other_users_device_is_hidden(
        self, client: AsyncClient, db_session, test_superuser, user_headers, monkeypatch
    ):

        device = await _create_device(db_session, test_superuser, "admin-device")
        manager = _FakeRemoteControlManager()
        monkeypatch.setattr(websocket, "get_websocket_manager", lambda: manager)

        resp = await client.post(
            f"/api/devices/{device.guid}/commands",
            json={"command": "pause", "payload": {}},
            headers=user_headers,
        )

        assert resp.status_code == 404
        assert manager.calls == []

    async def test_admin_can_send_command_to_any_device(
        self, client: AsyncClient, db_session, test_user, admin_headers, monkeypatch
    ):

        device = await _create_device(db_session, test_user, "user-device")
        manager = _FakeRemoteControlManager()
        monkeypatch.setattr(websocket, "get_websocket_manager", lambda: manager)

        resp = await client.post(
            f"/api/devices/{device.guid}/commands",
            json={"command": "seek", "payload": {"position": 42}},
            headers=admin_headers,
        )

        assert resp.status_code == 200
        assert manager.calls[0]["user_id"] == str(test_user.guid)
        assert manager.calls[0]["payload"] == {"position": 42}
        assert await _command_origins(db_session, device) == [{"channel": "admin"}]

    async def test_send_command_to_disconnected_device_logs_failure(
        self, client: AsyncClient, db_session, test_user, user_headers, monkeypatch
    ):
        from streamarr.infrastructure.messaging.websocket import RemoteControlError

        device = await _create_device(db_session, test_user, "offline-device")
        manager = _FakeRemoteControlManager(
            fail=RemoteControlError("Target device not connected")
        )
        monkeypatch.setattr(websocket, "get_websocket_manager", lambda: manager)

        resp = await client.post(
            f"/api/devices/{device.guid}/commands",
            json={"command": "pause", "payload": {}},
            headers={**user_headers, "X-Streamarr-Control": "android-media"},
        )

        assert resp.status_code == 409
        history = await client.get(
            f"/api/devices/{device.guid}/commands", headers=user_headers
        )
        assert history.status_code == 200
        entries = history.json()["items"]
        assert entries[0]["event_type"] == "session.command"
        assert "failed" in entries[0]["extra_data"]
        assert json.loads(entries[0]["extra_data"])["origin"] == {"channel": "unknown"}

    async def test_command_history_is_device_scoped(
        self, client: AsyncClient, db_session, test_user, user_headers, monkeypatch
    ):

        device = await _create_device(db_session, test_user, "history-device")
        other_device = await _create_device(db_session, test_user, "other-device")
        manager = _FakeRemoteControlManager()
        monkeypatch.setattr(websocket, "get_websocket_manager", lambda: manager)

        await client.post(
            f"/api/devices/{device.guid}/commands",
            json={"command": "pause", "payload": {}},
            headers=user_headers,
        )
        await client.post(
            f"/api/devices/{other_device.guid}/commands",
            json={"command": "stop", "payload": {}},
            headers=user_headers,
        )

        resp = await client.get(
            f"/api/devices/{device.guid}/commands", headers=user_headers
        )

        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] == 1
        assert "history-device" in data["items"][0]["extra_data"]

    async def test_send_message_command(
        self, client: AsyncClient, db_session, test_user, user_headers, monkeypatch
    ):

        device = await _create_device(db_session, test_user, "message-device")
        manager = _FakeRemoteControlManager()
        monkeypatch.setattr(websocket, "get_websocket_manager", lambda: manager)

        resp = await client.post(
            f"/api/devices/{device.guid}/commands",
            json={
                "command": "message",
                "payload": {"title": "Heads up", "text": "Playback will pause soon"},
            },
            headers=user_headers,
        )

        assert resp.status_code == 200
        assert resp.json()["command"] == "message"
        assert manager.calls[0]["payload"]["text"] == "Playback will pause soon"

    async def test_send_browse_command(
        self, client: AsyncClient, db_session, test_user, user_headers, monkeypatch
    ):

        device = await _create_device(db_session, test_user, "browse-device")
        manager = _FakeRemoteControlManager()
        monkeypatch.setattr(websocket, "get_websocket_manager", lambda: manager)
        item_guid = uuid.uuid4()

        resp = await client.post(
            f"/api/devices/{device.guid}/commands",
            json={
                "command": "browse",
                "payload": {
                    "route": "item",
                    "item_guid": str(item_guid),
                    "query": "ignored unless client wants it",
                },
            },
            headers=user_headers,
        )

        assert resp.status_code == 200
        assert resp.json()["command"] == "browse"
        assert manager.calls[0]["payload"]["route"] == "item"
        assert manager.calls[0]["payload"]["item_guid"] == str(item_guid)


class TestActiveDeviceSessions:
    async def test_presence_across_batches_keeps_order_and_unknown_devices(
        self, db_session, test_user, monkeypatch
    ):
        now = datetime.now(UTC)
        first = await _create_device(db_session, test_user, "pc")
        last = await _create_device(db_session, test_user, "phone")
        ids = ["pc", *(f"unregistered-{i}" for i in range(300)), "phone"]
        manager = _FakeRemoteControlManager(
            active_sessions=[
                {
                    "user_id": str(test_user.guid),
                    "device_id": key,
                    "connected_at": now,
                    "last_seen_at": now,
                }
                for key in ids
            ]
        )
        monkeypatch.setattr(websocket, "get_websocket_manager", lambda: manager)
        result = await player_sessions.active_sessions_response(db_session)
        assert [row.device_id for row in result.items] == ids
        assert result.items[0].device_guid == first.guid
        assert result.items[-1].device_guid == last.guid
        assert all(row.device_guid is None for row in result.items[1:-1])
        assert all(row.user_email == test_user.email for row in result.items)

    async def test_session_queries_batched_and_scoped_by_owner(
        self, db_session, test_db_engine, test_user, test_superuser, monkeypatch
    ):
        now = datetime.now(UTC)
        expected = []
        presence = []
        for owner in (test_superuser, test_user):
            for name in ("shared-tablet", "shared-pc", "shared-tv"):
                device = await _create_device(db_session, owner, name)
                expected.append((owner.guid, device.guid))
                presence.append({
                    "user_id": str(owner.guid),
                    "device_id": name,
                    "connected_at": now,
                    "last_seen_at": now,
                })
        manager = _FakeRemoteControlManager(active_sessions=presence)
        monkeypatch.setattr(websocket, "get_websocket_manager", lambda: manager)
        queries = []

        def capture(_conn, _cursor, statement, *_args):
            if statement.lstrip().upper().startswith("SELECT"):
                queries.append(statement)

        engine = test_db_engine.sync_engine
        event.listen(engine, "before_cursor_execute", capture)
        try:
            result = await player_sessions.active_sessions_response(db_session)
            assert [(item.user_id, item.device_guid) for item in result.items] == expected
            assert len(queries) <= 2
            assert all("device_info" not in query for query in queries)
            queries.clear()
            page = await player_sessions.get_my_devices(1, 20, test_user, db_session)
            assert page.total == 3
            assert len(queries) == 1
            beyond = await player_sessions.get_my_devices(4, 2, test_user, db_session)
            assert not beyond.items and beyond.total == page.total
        finally:
            event.remove(engine, "before_cursor_execute", capture)

    async def test_list_my_active_sessions(
        self, client: AsyncClient, db_session, test_user, user_headers, monkeypatch
    ):

        device = await _create_device(db_session, test_user, "living-room")
        device.is_playing = True
        device.current_media_title = "Session Movie"
        device.current_playback_position = 90
        device.current_playback_duration = 360
        await db_session.commit()

        now = datetime.now(UTC)
        manager = _FakeRemoteControlManager(
            active_sessions=[
                {
                    "user_id": str(test_user.guid),
                    "device_id": "living-room",
                    "connection_count": 2,
                    "subscription_count": 3,
                    "connected_at": now,
                    "last_seen_at": now,
                }
            ]
        )
        monkeypatch.setattr(websocket, "get_websocket_manager", lambda: manager)

        resp = await client.get("/api/devices/sessions/active/me", headers=user_headers)

        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] == 1
        assert data["items"][0]["device_guid"] == str(device.guid)
        assert data["items"][0]["device_id"] == "living-room"
        assert data["items"][0]["connection_count"] == 2
        assert data["items"][0]["subscription_count"] == 3
        assert data["items"][0]["playback_state"] == "playing"
        assert data["items"][0]["is_playing"] is True
        assert data["items"][0]["current_media_title"] == "Session Movie"
        assert data["items"][0]["progress_percentage"] == 25

    async def test_list_my_active_sessions_filters_other_users(
        self,
        client: AsyncClient,
        db_session,
        test_user,
        test_superuser,
        user_headers,
        monkeypatch,
    ):

        await _create_device(db_session, test_user, "user-device")
        await _create_device(db_session, test_superuser, "admin-device")
        now = datetime.now(UTC)
        manager = _FakeRemoteControlManager(
            active_sessions=[
                {
                    "user_id": str(test_user.guid),
                    "device_id": "user-device",
                    "connection_count": 1,
                    "subscription_count": 0,
                    "connected_at": now,
                    "last_seen_at": now,
                },
                {
                    "user_id": str(test_superuser.guid),
                    "device_id": "admin-device",
                    "connection_count": 1,
                    "subscription_count": 0,
                    "connected_at": now,
                    "last_seen_at": now,
                },
            ]
        )
        monkeypatch.setattr(websocket, "get_websocket_manager", lambda: manager)

        resp = await client.get("/api/devices/sessions/active/me", headers=user_headers)

        assert resp.status_code == 200
        assert resp.json()["total"] == 1
        assert resp.json()["items"][0]["device_id"] == "user-device"

    async def test_admin_can_list_all_active_sessions(
        self,
        client: AsyncClient,
        db_session,
        test_user,
        test_superuser,
        admin_headers,
        monkeypatch,
    ):

        await _create_device(db_session, test_user, "user-device")
        await _create_device(db_session, test_superuser, "admin-device")
        now = datetime.now(UTC)
        manager = _FakeRemoteControlManager(
            active_sessions=[
                {
                    "user_id": str(test_user.guid),
                    "device_id": "user-device",
                    "connection_count": 1,
                    "subscription_count": 0,
                    "connected_at": now,
                    "last_seen_at": now,
                },
                {
                    "user_id": str(test_superuser.guid),
                    "device_id": "admin-device",
                    "connection_count": 1,
                    "subscription_count": 0,
                    "connected_at": now,
                    "last_seen_at": now,
                },
            ]
        )
        monkeypatch.setattr(websocket, "get_websocket_manager", lambda: manager)

        resp = await client.get("/api/devices/sessions/active", headers=admin_headers)

        assert resp.status_code == 200
        assert resp.json()["total"] == 2

    async def test_regular_user_cannot_list_all_active_sessions(
        self, client: AsyncClient, user_headers
    ):
        resp = await client.get("/api/devices/sessions/active", headers=user_headers)

        assert resp.status_code == 403


class TestDeviceSessionContract:
    async def test_get_device_session_contract(
        self, client: AsyncClient, db_session, test_user, user_headers, monkeypatch
    ):

        device = await _create_device(db_session, test_user, "living-room")
        media_guid = uuid.uuid4()
        device.device_info = {
            "capabilities": {
                "profile_id": "browser",
                "supported_video_codecs": ["h264"],
                "supported_audio_codecs": ["aac"],
            },
            "queue_state": {
                "items": [
                    {"media_guid": str(media_guid), "media_title": "Queue Movie"}
                ],
                "start_index": 0,
                "current_index": 0,
                "repeat_mode": "REPEAT_OFF",
                "shuffle": False,
            },
        }
        device.is_playing = True
        device.current_media_guid = media_guid
        device.current_media_type = "movie"
        device.current_media_title = "Queue Movie"
        device.current_playback_position = 60
        device.current_playback_duration = 240
        await db_session.commit()

        now = datetime.now(UTC)
        manager = _FakeRemoteControlManager(
            active_sessions=[
                {
                    "user_id": str(test_user.guid),
                    "device_id": "living-room",
                    "connection_count": 1,
                    "subscription_count": 1,
                    "connected_at": now,
                    "last_seen_at": now,
                }
            ]
        )
        monkeypatch.setattr(websocket, "get_websocket_manager", lambda: manager)

        resp = await client.get(
            "/api/devices/by-id/living-room/session",
            headers=user_headers,
        )

        assert resp.status_code == 200
        data = resp.json()
        assert data["device"]["device_id"] == "living-room"
        assert data["device"]["is_ws_connected"] is True
        assert data["active_session"]["device_id"] == "living-room"
        assert data["capabilities"]["profile_id"] == "browser"
        assert data["now_playing"]["media_guid"] == str(media_guid)
        assert data["now_playing"]["playback_state"] == "playing"
        assert data["now_playing"]["progress_percentage"] == 25
        assert data["queue_state"]["items"][0]["media_title"] == "Queue Movie"

    async def test_admin_can_get_device_session_contract_by_guid(
        self,
        client: AsyncClient,
        db_session,
        test_user,
        admin_headers,
        monkeypatch,
    ):

        device = await _create_device(db_session, test_user, "managed-living-room")
        device.is_playing = True
        device.current_media_title = "Managed Movie"
        device.current_playback_position = 30
        device.current_playback_duration = 120
        await db_session.commit()

        now = datetime.now(UTC)
        manager = _FakeRemoteControlManager(
            active_sessions=[
                {
                    "user_id": str(test_user.guid),
                    "device_id": "managed-living-room",
                    "connection_count": 1,
                    "subscription_count": 0,
                    "connected_at": now,
                    "last_seen_at": now,
                }
            ]
        )
        monkeypatch.setattr(websocket, "get_websocket_manager", lambda: manager)

        resp = await client.get(
            f"/api/devices/{device.guid}/session",
            headers=admin_headers,
        )

        assert resp.status_code == 200
        data = resp.json()
        assert data["device"]["device_id"] == "managed-living-room"
        assert data["device"]["is_ws_connected"] is True
        assert data["active_session"]["device_id"] == "managed-living-room"
        assert data["now_playing"]["media_title"] == "Managed Movie"
        assert data["now_playing"]["progress_percentage"] == 25

    async def test_regular_user_cannot_get_other_device_session_by_guid(
        self, client: AsyncClient, db_session, test_superuser, user_headers
    ):
        device = await _create_device(db_session, test_superuser, "admin-living-room")

        resp = await client.get(
            f"/api/devices/{device.guid}/session",
            headers=user_headers,
        )

        assert resp.status_code == 404


class TestDeviceSessionUsers:
    async def test_owner_can_add_list_and_remove_session_user(
        self, client: AsyncClient, db_session, test_user, user_headers
    ):
        device = await _create_device(db_session, test_user, "shared-tv")
        guest = User(
            guid=uuid.uuid4(),
            email="guest@example.com",
            first_name="Guest",
            last_name="Viewer",
            is_active=True,
        )
        db_session.add(guest)
        await db_session.commit()
        await db_session.refresh(guest)

        added = await client.post(
            f"/api/devices/{device.guid}/session-users",
            headers=user_headers,
            json={"user_guid": str(guest.guid)},
        )

        assert added.status_code == 200
        data = added.json()
        assert data["total"] == 1
        assert data["items"][0]["guid"] == str(guest.guid)
        assert data["items"][0]["name"] == "Guest Viewer"

        await db_session.refresh(device)
        assert str(guest.guid) in device.device_info["session_user_ids"]

        listed = await client.get(
            f"/api/devices/{device.guid}/session-users",
            headers=user_headers,
        )
        assert listed.status_code == 200
        assert listed.json()["total"] == 1

        removed = await client.delete(
            f"/api/devices/{device.guid}/session-users/{guest.guid}",
            headers=user_headers,
        )
        assert removed.status_code == 200
        assert removed.json()["items"] == []

    async def test_other_users_device_is_hidden(
        self, client: AsyncClient, db_session, test_superuser, user_headers
    ):
        device = await _create_device(db_session, test_superuser, "admin-tv")

        resp = await client.get(
            f"/api/devices/{device.guid}/session-users",
            headers=user_headers,
        )

        assert resp.status_code == 404

    async def test_admin_can_manage_session_users(
        self, client: AsyncClient, db_session, test_user, admin_headers
    ):
        device = await _create_device(db_session, test_user, "managed-tv")

        resp = await client.post(
            f"/api/devices/{device.guid}/session-users",
            headers=admin_headers,
            json={"user_guid": str(test_user.guid)},
        )

        assert resp.status_code == 200
        assert resp.json()["items"][0]["email"] == test_user.email


class TestDeviceOfflineItems:
    async def test_owner_can_add_list_update_and_remove_offline_item(
        self, client: AsyncClient, db_session, test_user, user_headers
    ):
        device = await _create_device(db_session, test_user, "mobile-phone")
        media_item = await _create_media_item(db_session)

        added = await client.post(
            f"/api/devices/{device.guid}/offline-items",
            headers=user_headers,
            json={
                "media_guid": str(media_item.guid),
                "status": "downloading",
                "progress": 25,
                "downloaded_bytes": 1000,
                "total_bytes": 4000,
            },
        )

        assert added.status_code == 200
        data = added.json()
        assert data["total"] == 1
        assert data["items"][0]["media_guid"] == str(media_item.guid)
        assert data["items"][0]["media_title"] == "Offline Movie"
        assert data["items"][0]["status"] == "downloading"
        assert data["items"][0]["progress"] == 25

        updated = await client.post(
            f"/api/devices/{device.guid}/offline-items",
            headers=user_headers,
            json={
                "media_guid": str(media_item.guid),
                "status": "ready",
                "progress": 100,
            },
        )
        assert updated.status_code == 200
        assert updated.json()["items"][0]["status"] == "ready"
        assert updated.json()["items"][0]["progress"] == 100

        listed = await client.get(
            f"/api/devices/{device.guid}/offline-items",
            headers=user_headers,
        )
        assert listed.status_code == 200
        assert listed.json()["total"] == 1

        removed = await client.delete(
            f"/api/devices/{device.guid}/offline-items/{media_item.guid}",
            headers=user_headers,
        )
        assert removed.status_code == 200
        assert removed.json()["items"] == []

    async def test_other_users_offline_items_are_hidden(
        self, client: AsyncClient, db_session, test_superuser, user_headers
    ):
        device = await _create_device(db_session, test_superuser, "admin-phone")

        resp = await client.get(
            f"/api/devices/{device.guid}/offline-items",
            headers=user_headers,
        )

        assert resp.status_code == 404

    async def test_admin_can_manage_offline_items(
        self, client: AsyncClient, db_session, test_user, admin_headers
    ):
        device = await _create_device(db_session, test_user, "managed-phone")
        media_item = await _create_media_item(db_session, "Admin Offline")

        resp = await client.post(
            f"/api/devices/{device.guid}/offline-items",
            headers=admin_headers,
            json={"media_guid": str(media_item.guid), "status": "queued"},
        )

        assert resp.status_code == 200
        assert resp.json()["items"][0]["media_title"] == "Admin Offline"

        log_result = await db_session.execute(
            select(ActivityLog).where(ActivityLog.event_type == "offline.item_update")
        )
        assert str(media_item.guid) in log_result.scalar_one().extra_data

    async def test_unknown_offline_media_returns_404(
        self, client: AsyncClient, db_session, test_user, user_headers
    ):
        device = await _create_device(db_session, test_user, "mobile-phone")

        resp = await client.post(
            f"/api/devices/{device.guid}/offline-items",
            headers=user_headers,
            json={"media_guid": str(uuid.uuid4()), "status": "queued"},
        )

        assert resp.status_code == 404

    async def test_owner_can_request_offline_sync_for_multiple_items(
        self, client: AsyncClient, db_session, test_user, user_headers
    ):
        device = await _create_device(db_session, test_user, "sync-phone")
        first = await _create_media_item(db_session, "First Offline")
        second = await _create_media_item(db_session, "Second Offline")

        resp = await client.post(
            f"/api/devices/{device.guid}/offline-items/sync-request",
            headers=user_headers,
            json={"media_guids": [str(first.guid), str(second.guid)]},
        )

        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] == 2
        assert {item["media_guid"] for item in data["items"]} == {
            str(first.guid),
            str(second.guid),
        }
        assert {item["status"] for item in data["items"]} == {"queued"}

        log_result = await db_session.execute(
            select(ActivityLog).where(ActivityLog.event_type == "offline.sync_request")
        )
        assert len(log_result.scalars().all()) == 2

    async def test_offline_sync_request_enforces_library_permissions(
        self, client: AsyncClient, db_session, test_user, user_headers
    ):
        test_user.allowed_libraries = []
        device = await _create_device(db_session, test_user, "blocked-sync-phone")
        media_item = await _create_media_item(db_session)
        await db_session.commit()

        resp = await client.post(
            f"/api/devices/{device.guid}/offline-items/sync-request",
            headers=user_headers,
            json={"media_guids": [str(media_item.guid)]},
        )

        assert resp.status_code == 403

    async def test_offline_sync_request_enforces_download_limit(
        self, client: AsyncClient, db_session, test_user, user_headers
    ):
        test_user.offline_download_limit = 1
        device = await _create_device(db_session, test_user, "limited-sync-phone")
        first = await _create_media_item(db_session, "First Offline")
        second = await _create_media_item(db_session, "Second Offline")
        await db_session.commit()

        resp = await client.post(
            f"/api/devices/{device.guid}/offline-items/sync-request",
            headers=user_headers,
            json={"media_guids": [str(first.guid), str(second.guid)]},
        )

        assert resp.status_code == 403

    async def test_disabled_downloads_block_queue_update_and_file(
        self, client: AsyncClient, db_session, test_user, user_headers
    ):
        test_user.offline_download_limit = 0
        device = await _create_device(db_session, test_user, "disabled-phone")
        item = await _create_media_item(db_session, "Offline")
        file = await _create_media_file(db_session, item)
        await db_session.commit()
        path = f"/api/devices/{device.guid}/offline-items"
        for url, body in [
            (path, {"media_guid": str(item.guid), "status": "queued"}),
            (path + "/sync-request", {"media_guids": [str(item.guid)]}),
        ]:
            response = await client.post(url, headers=user_headers, json=body)
            assert response.status_code == 403
        response = await client.get(
            f"/api/media/{item.guid}/files/{file.guid}/download", headers=user_headers
        )
        assert response.status_code == 403

    async def test_owner_can_get_offline_manifest(
        self, client: AsyncClient, db_session, test_user, user_headers
    ):
        device = await _create_device(db_session, test_user, "manifest-phone")
        media_item = await _create_media_item(
            db_session,
            "Manifest Offline",
        )
        media_item.extra_data = json.dumps(
            {
                "subtitles": [
                    {
                        "id": "upload:en",
                        "language": "en",
                        "title": "Uploaded English",
                        "format": "srt",
                        "path": "uploaded:upload:en",
                        "is_default": True,
                    },
                    {
                        "id": "opensubtitles:de",
                        "language": "de",
                        "title": "Remote German",
                        "format": "srt",
                        "url": "https://subs.example/de.srt",
                    },
                ]
            }
        )
        media_file = await _create_media_file(db_session, media_item)

        from streamarr.modules.media.models.media import MediaRelease

        release = MediaRelease(
            guid=uuid.uuid4(),
            title="Fixture",
            media_item_guid=media_item.guid,
            release_metadata={"source": "cam"},
        )
        db_session.add(release)
        await db_session.flush()
        media_file.source_release_guid = release.guid
        await db_session.commit()

        await client.post(
            f"/api/devices/{device.guid}/offline-items",
            headers=user_headers,
            json={
                "media_guid": str(media_item.guid),
                "file_guid": str(media_file.guid),
                "status": "ready",
                "progress": 100,
            },
        )

        resp = await client.get(
            f"/api/devices/{device.guid}/offline-items/manifest",
            headers=user_headers,
        )

        assert resp.status_code == 200
        data = resp.json()
        assert data["device_id"] == "manifest-phone"
        assert data["total"] == 1
        item = data["items"][0]
        assert item["media_guid"] == str(media_item.guid)
        assert item["file_guid"] == str(media_file.guid)
        assert item["quality_warning"] == {
            "source_id": str(release.guid),
            "kind": "cam",
            "download": False,
        }
        assert item["download_url"] == (
            f"/api/media/{media_item.guid}/files/{media_file.guid}/download"
        )
        assert item["file_size"] == 123456
        assert item["duration"] == media_item.duration
        subtitles = {subtitle["id"]: subtitle for subtitle in item["subtitles"]}
        assert subtitles["upload:en"]["content_url"] == (
            f"/api/media/{media_item.guid}/subtitles/upload:en/content"
        )
        assert subtitles["opensubtitles:de"]["url"] == "https://subs.example/de.srt"
        assert subtitles["opensubtitles:de"]["content_url"] == (
            f"/api/media/{media_item.guid}/subtitles/opensubtitles:de/content"
        )

    async def test_offline_manifest_omits_removed_items(
        self, client: AsyncClient, db_session, test_user, user_headers
    ):
        device = await _create_device(db_session, test_user, "removed-manifest-phone")
        media_item = await _create_media_item(db_session, "Removed Offline")

        listed = await client.post(
            f"/api/devices/{device.guid}/offline-items",
            headers=user_headers,
            json={"media_guid": str(media_item.guid), "status": "removed"},
        )
        assert listed.status_code == 200
        assert listed.json()["items"][0]["status"] == "removed"

        resp = await client.get(
            f"/api/devices/{device.guid}/offline-items/manifest",
            headers=user_headers,
        )

        assert resp.status_code == 200
        assert resp.json()["items"] == []


# ---------------------------------------------------------------------------
# Admin device endpoints
# ---------------------------------------------------------------------------
class TestAdminDevices:
    async def test_list_all_devices(self, client: AsyncClient, db_session, test_user, test_superuser, admin_headers):
        await _create_device(db_session, test_user, "u-dev")
        await _create_device(db_session, test_superuser, "a-dev")

        resp = await client.get("/api/devices", headers=admin_headers)
        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] >= 2

    async def test_list_all_devices_regular_user_forbidden(self, client: AsyncClient, user_headers):
        resp = await client.get("/api/devices", headers=user_headers)
        assert resp.status_code == 403

    async def test_admin_get_device(self, client: AsyncClient, db_session, test_user, admin_headers):
        device = await _create_device(db_session, test_user)

        resp = await client.get(f"/api/devices/{device.guid}", headers=admin_headers)
        assert resp.status_code == 200
        assert resp.json()["device_id"] == "dev-001"

    async def test_admin_update_device_trusted(self, client: AsyncClient, db_session, test_user, admin_headers):
        device = await _create_device(db_session, test_user)

        resp = await client.put(
            f"/api/devices/{device.guid}",
            json={"is_trusted": True},
            headers=admin_headers,
        )
        assert resp.status_code == 200
        assert resp.json()["is_trusted"] is True

    async def test_admin_delete_device(self, client: AsyncClient, db_session, test_user, admin_headers):
        device = await _create_device(db_session, test_user)

        resp = await client.delete(f"/api/devices/{device.guid}", headers=admin_headers)
        assert resp.status_code == 204

    async def test_admin_get_user_devices(self, client: AsyncClient, db_session, test_user, admin_headers):
        await _create_device(db_session, test_user, "x1")
        await _create_device(db_session, test_user, "x2")

        resp = await client.get(f"/api/devices/user/{test_user.guid}", headers=admin_headers)
        assert resp.status_code == 200
        assert resp.json()["total"] >= 2

    async def test_admin_delete_device_permanent(
        self, client: AsyncClient, db_session, test_user, admin_headers
    ):
        """Admin permanent delete removes device entirely."""
        device = await _create_device(db_session, test_user, "perm-del")

        resp = await client.delete(
            f"/api/devices/{device.guid}?permanent=true",
            headers=admin_headers,
        )
        assert resp.status_code == 204

        # Should be completely gone
        resp = await client.get(f"/api/devices/{device.guid}", headers=admin_headers)
        assert resp.status_code == 404

    async def test_admin_delete_device_not_found(
        self, client: AsyncClient, admin_headers
    ):
        resp = await client.delete(
            f"/api/devices/{uuid.uuid4()}", headers=admin_headers
        )
        assert resp.status_code == 404

    async def test_admin_get_device_not_found(
        self, client: AsyncClient, admin_headers
    ):
        resp = await client.get(
            f"/api/devices/{uuid.uuid4()}", headers=admin_headers
        )
        assert resp.status_code == 404

    async def test_admin_update_device_not_found(
        self, client: AsyncClient, admin_headers
    ):
        resp = await client.put(
            f"/api/devices/{uuid.uuid4()}",
            json={"name": "Ghost"},
            headers=admin_headers,
        )
        assert resp.status_code == 404

    async def test_admin_list_devices_search(
        self, client: AsyncClient, db_session, test_user, test_superuser, admin_headers
    ):
        """Admin can search devices by name."""
        await _create_device(db_session, test_user, "searchable-xyz")

        resp = await client.get(
            "/api/devices?search=searchable", headers=admin_headers
        )
        assert resp.status_code == 200

    async def test_admin_list_devices_include_inactive(
        self, client: AsyncClient, db_session, test_user, test_superuser, admin_headers
    ):
        """Admin can include inactive devices."""
        resp = await client.get(
            "/api/devices?include_inactive=true", headers=admin_headers
        )
        assert resp.status_code == 200

    async def test_admin_get_user_devices_with_include_inactive(
        self, client: AsyncClient, db_session, test_user, test_superuser, admin_headers
    ):
        await _create_device(db_session, test_user, "ia-dev")

        resp = await client.get(
            f"/api/devices/user/{test_user.guid}?include_inactive=true",
            headers=admin_headers,
        )
        assert resp.status_code == 200

    async def test_admin_update_device_name(
        self, client: AsyncClient, db_session, test_user, admin_headers
    ):
        """Admin can update device name and the response includes user info."""
        device = await _create_device(db_session, test_user, "rename-me")

        resp = await client.put(
            f"/api/devices/{device.guid}",
            json={"name": "Renamed Device"},
            headers=admin_headers,
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["name"] == "Renamed Device"


class TestMyDevicesPagination:
    async def test_my_devices_pagination(
        self, client: AsyncClient, db_session, test_user, user_headers
    ):
        """User device pagination works correctly."""
        for i in range(5):
            await _create_device(db_session, test_user, f"pg-dev-{i}")

        resp = await client.get(
            "/api/devices/me?page=1&page_size=2", headers=user_headers
        )
        assert resp.status_code == 200
        data = resp.json()
        assert len(data["items"]) == 2
        assert data["total"] >= 5

    async def test_update_my_device_not_found(
        self, client: AsyncClient, user_headers
    ):
        resp = await client.put(
            f"/api/devices/me/{uuid.uuid4()}",
            json={"name": "Nobody"},
            headers=user_headers,
        )
        assert resp.status_code == 404

    async def test_delete_my_device_not_found(
        self, client: AsyncClient, user_headers
    ):
        resp = await client.delete(
            f"/api/devices/me/{uuid.uuid4()}", headers=user_headers
        )
        assert resp.status_code == 404


@pytest.mark.parametrize("kind", [MediaType.MOVIES, MediaType.EPISODES])
async def test_remote_video_scene_uses_own_device_and_actual_position(
    client, db_session, test_user, test_user2, user_headers, tmp_path, monkeypatch, kind, preview_switches
):
    from io import BytesIO

    from PIL import Image

    from streamarr.modules.playback.services import trickplay

    video = await _create_media_item(db_session)
    video.media_type = kind
    await _create_media_file(db_session, video)
    device = await _create_device(db_session, test_user)
    other = await _create_device(db_session, test_user2, "foreign")
    for row in (device, other):
        row.current_media_guid = video.guid
        row.current_playback_position = 1125
    await db_session.commit()
    monkeypatch.setattr(trickplay, "cache_dir", lambda _: tmp_path)
    url = f"/api/devices/by-id/dev-001/scene/{video.guid}"
    assert (await client.get(url.replace("dev-001", "foreign"), headers=user_headers)).status_code == 404
    assert (await client.get(url.replace(str(video.guid), str(uuid.uuid4())), headers=user_headers)).status_code == 404
    assert (await client.get(url, headers=user_headers)).status_code == 204
    sheet = Image.new("RGB", (320, 180))
    sheet.paste("red", (64, 18, 96, 36))
    sheet.save(tmp_path / "sprite_002.webp", lossless=True)
    response = await client.get(url, headers=user_headers)
    assert response.status_code == 200
    assert "no-store" in response.headers["cache-control"]
    frame = Image.open(BytesIO(response.content))
    assert frame.size == (32, 18)
    assert frame.getpixel((16, 9))[0] > 230
    settings = preview_switches["MOVIE" if kind == MediaType.MOVIES else "SHOW"]
    settings.preview = {"interval_seconds": 60, "card": "off", "link": "off"}
    await db_session.commit()
    assert (await client.get(url, headers=user_headers)).status_code == 204
    hero = url + "?surface=hero&cell=9876"
    assert (await client.get(hero, headers={**user_headers, "X-Streamarr-Remote":"1"})).status_code == 204
    shot = await client.get(hero, headers=user_headers)
    assert shot.status_code == 200
    assert Image.open(BytesIO(shot.content)).getpixel((16, 9))[0] < 30
    assert (await client.get(url + "?surface=bad", headers=user_headers)).status_code == 422


@pytest.mark.parametrize("kind", [MediaType.MOVIES, MediaType.EPISODES])
@pytest.mark.usefixtures("preview_switches")
async def test_companion_scene_requires_fresh_owned_game_playback(
    client, db_session, test_user, test_user2, user_headers, tmp_path, monkeypatch, kind
):
    from types import SimpleNamespace

    from PIL import Image

    from streamarr.modules.gaming.services import coordinator
    from streamarr.modules.playback.services import trickplay

    # A companion has its own position and needs no primary device playback.
    video = await _create_media_item(db_session)
    video.media_type = kind
    await _create_media_file(db_session, video)
    await db_session.commit()
    monkeypatch.setattr(trickplay, "cache_dir", lambda _: tmp_path)
    Image.new("RGB", (320, 180), "red").save(tmp_path / "sprite_002.webp")

    sid = str(uuid.uuid4())
    await coordinator.record_session(
        user_id=str(test_user.guid), session_id=sid, media_id=str(uuid.uuid4())
    )
    url = f"/api/devices/game/{sid}/scene/{video.guid}"
    media = {
        "kind": "episode" if kind == MediaType.EPISODES else "movie",
        "guid": str(video.guid),
        "position": 1125.7,
        "paused": False,
    }
    await coordinator.update_session_context(sid, {"media": media})
    response = await client.get(url, headers=user_headers)
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/jpeg"
    assert "no-store" in response.headers["cache-control"]

    with monkeypatch.context() as patch:
        expired = coordinator.time.time() + 13
        patch.setattr(coordinator, "time", SimpleNamespace(time=lambda: expired))
        assert (await client.get(url, headers=user_headers)).status_code == 404

    for changes in ({"paused": True}, {"parked": True}, {"guid": str(uuid.uuid4())}):
        await coordinator.update_session_context(sid, {"media": media | changes})
        assert (await client.get(url, headers=user_headers)).status_code == 404

    await coordinator.update_session_context(sid, {"media": media})
    await coordinator.record_session(
        user_id=str(test_user2.guid), session_id=sid, media_id=str(uuid.uuid4())
    )
    assert (await client.get(url, headers=user_headers)).status_code == 404


async def test_media_push_snapshot_only_connected_owned_non_game(client, db_session, test_user, test_user2, user_headers, monkeypatch):
    from streamarr.infrastructure.messaging.websocket import get_websocket_manager

    video = await _create_media_item(db_session)
    video.media_type = MediaType.EPISODES
    own = await _create_device(db_session, test_user, "desktop-pc")
    other = await _create_device(db_session, test_user2, "desktop-other")
    for row in (own, other):
        row.current_media_guid = video.guid
        row.current_media_type = "episode"
    await db_session.commit()
    path = "/api/coordinator/sessions/push"
    response = await client.post(path, headers=user_headers, json={"device": str(uuid.uuid4()), "media": True})
    auth = {"Authorization": "Push " + response.json()["token"]}
    online = {"desktop-other"}
    monkeypatch.setattr(get_websocket_manager(), "get_connected_device_ids_for_user", lambda _: online)
    url = path + "/media?local_device=phone"
    assert (await client.get(path + "/media", headers=auth)).status_code == 422
    assert (
        await client.get(path + "/media?local_device=", headers=auth)
    ).status_code == 422
    assert (await client.get(url, headers=auth)).json() == {"sessions": []}
    online.add("desktop-pc")
    (card,) = (await client.get(url, headers=auth)).json()["sessions"]
    assert card["device"] == "desktop-pc"
    for key in ("browser", "tablet", "phone"):
        row = await _create_device(db_session, test_user, key)
        row.current_media_guid = video.guid
        row.current_media_type = "episode"
        online.add(key)
    await db_session.commit()
    cards = (await client.get(url, headers=auth)).json()["sessions"]
    assert {card["device"] for card in cards} == {"desktop-pc", "browser", "tablet"}
    video.media_type = MediaType.GAMES
    await db_session.commit()
    assert (await client.get(url, headers=auth)).json() == {"sessions": []}


@pytest.mark.parametrize("kind", ["episode", "song"])
async def test_only_owner_can_stop_exact_active_companion(
    client, test_user, test_user2, user_headers, kind
):
    from streamarr.modules.gaming.services import coordinator

    sid = uuid.uuid4().hex[:16]
    guid = str(uuid.uuid4())
    playback_id = str(uuid.uuid4())
    player = {"id": "p1", "kind": "desktop", "action": "join"}
    media = {"guid": guid, "kind": kind, "position": 36, "playback_id": playback_id}
    url = f"/api/devices/game/{sid}/companion/{playback_id}?media_guid={guid}"

    async def record(owner):
        await coordinator.record_session(
            user_id=str(owner.guid), session_id=sid, media_id=str(uuid.uuid4())
        )
        await coordinator.update_session_context(sid, {"media": media}, player)

    await record(test_user2)
    assert (await client.delete(url, headers=user_headers)).status_code == 404
    await record(test_user)
    stale = url.replace(playback_id, str(uuid.uuid4()))
    assert (await client.delete(stale, headers=user_headers)).status_code == 409
    await coordinator.update_session_context(
        sid, {"media": media | {"paused": True}}, player
    )
    assert (await client.delete(url, headers=user_headers)).status_code == 404
    before = await coordinator.update_session_context(sid, {"media": media}, player)
    assert "stop_playback_id" not in before
    assert (await client.delete(url, headers=user_headers)).status_code == 204
    heartbeat = await coordinator.update_session_context(sid, {"media": media}, player)
    assert heartbeat["stop_playback_id"] == playback_id
    later = media | {"playback_id": str(uuid.uuid4())}
    heartbeat = await coordinator.update_session_context(sid, {"media": later}, player)
    assert "stop_playback_id" not in heartbeat
    assert (await coordinator.get_session_record(sid))["user_id"] == str(test_user.guid)
