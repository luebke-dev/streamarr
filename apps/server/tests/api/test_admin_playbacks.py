from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import UUID, uuid4

import httpx
import pytest

from streamarr.modules.admin.routes import admin_playbacks as api
from streamarr.modules.admin.services import admin_playbacks
from streamarr.modules.admin.services.admin_playbacks import playback_ref
from streamarr.modules.devices.models.device import Device
from streamarr.modules.media.models.media import MediaItem, MediaType
from streamarr.modules.transcoding.schemas.transcoding import TranscodingSessionRead

from .test_sessions_api import _make_session

URL = "/api/sessions/active"


@pytest.fixture
def live(monkeypatch, test_user):
    state = SimpleNamespace(online=[], games=[], sessions=[])
    ws = Mock()
    ws.get_active_device_sessions.return_value = state.online
    monkeypatch.setattr(admin_playbacks, "get_websocket_manager", lambda: ws)
    state.monitor = AsyncMock(return_value=state.games)
    monkeypatch.setattr(api.session_control, "monitored_sessions", state.monitor)
    state.encoder = AsyncMock()
    state.encoder.get_sessions_with_status.return_value = state
    state.encoder.terminate_session.return_value = {"success": True}
    monkeypatch.setattr(api, "get_transcoding_session_service", lambda: state.encoder)
    state.owner_uuid = test_user.guid
    state.owner = str(test_user.guid)
    return state


def player(db, live, **kwargs):
    device = Device(
        user_id=live.owner_uuid,
        device_id=str(uuid4()),
        is_active=True,
        current_media_guid=uuid4(),
        current_media_title="Song",
        current_media_type="song",
        is_playing=True,
    )
    for k, v in kwargs.items():
        setattr(device, k, v)
    db.add(device)
    live.online.append({"user_id": live.owner, "device_id": device.device_id})
    return device


async def test_admin_only(client, user_headers):
    assert (await client.get(URL, headers=user_headers)).status_code == 403
    assert (
        await client.delete(URL + "/game/example", headers=user_headers)
    ).status_code == 403


async def test_unified_active_only(
    client, admin_headers, live, db_session, monkeypatch
):
    from streamarr.modules.admin.services import system_monitor

    point = {
        "hosts": [{"id": "default", "name": "Games"}, {"id": "other", "name": "Video"}]
    }
    monkeypatch.setattr(system_monitor, "latest_point", AsyncMock(return_value=point))
    live.games.extend(
        [
            {
                "user_id": live.owner,
                "session_id": "g",
                "devices": 2,
                "title": "Test",
                "runner_id": "default",
            },
            {"user_id": live.owner, "session_id": "parked", "devices": 0},
        ]
    )
    trans = TranscodingSessionRead.from_session(_make_session(live.owner))
    trans.runner_id = "other"
    live.sessions.extend(
        [
            trans,
            trans.model_copy(update={"is_active": False}),
            trans.model_copy(update={"container_status": "exited"}),
            trans.model_copy(update={"status": "failed"}),
        ]
    )
    send = AsyncMock()
    monkeypatch.setattr(api.commands, "send_device_command", send)
    selected = player(
        db_session,
        live,
        current_media_guid=UUID(trans.content_id),
        device_info={"playback_ref": playback_ref(trans.session_id)},
    )
    player(
        db_session,
        live,
        current_media_guid=UUID(trans.content_id),
        device_info={"playback_ref": playback_ref("private-token")},
    )
    player(db_session, live, is_playing=False)
    player(db_session, live, current_media_type="game")
    player(db_session, live, current_media_guid=None, is_playing=False)
    await db_session.commit()
    response = await client.get(URL, headers=admin_headers)
    assert response.status_code == 200
    data = response.json()
    live.encoder.get_sessions_with_status.assert_awaited_once_with(
        active_only=True, auto_cleanup=False
    )
    assert data["active_count"] == 3
    assert "resources" not in data
    assert {s["kind"]: s.get("runner_name") for s in data["sessions"]} == {
        "game": "Games",
        "transcode": "Video",
        "direct": None,
    }
    assert sorted(s["kind"] for s in data["sessions"]) == [
        "direct",
        "game",
        "transcode",
    ]
    assert "private-token" not in response.text and "device_id" not in response.text
    assert (
        await client.delete(
            URL + "/transcode/" + trans.session_id, headers=admin_headers
        )
    ).status_code == 200
    live.encoder.terminate_session.assert_awaited_once_with(trans.session_id)
    send.assert_awaited_once()
    assert send.await_args.args[0] == selected.guid
    assert send.await_args.args[1].command == "stop"


@pytest.mark.usefixtures("preview_switches")
async def test_parked_games_are_separate_from_active_counts(
    client, admin_headers, user_headers, live, monkeypatch
):
    ticket = AsyncMock(return_value="ticket")
    monkeypatch.setattr(api, "preview_ticket", ticket)
    live.games.extend(
        [
            {
                "session_id": "away",
                "devices": 0,
                "title": "Game",
                "user_id": live.owner,
                "duration_seconds": 1000,
            },
            {"session_id": "here", "devices": 1, "user_id": live.owner},
        ]
    )
    url = URL + "?include_parked=true"
    assert (await client.get(url, headers=user_headers)).status_code == 403
    result = (await client.get(url, headers=admin_headers)).json()
    assert result["active_count"] == result["parked_count"] == 1
    playing, parked = result["sessions"]
    assert playing["parked"] is False
    assert parked["parked"] is True and parked["content_title"] == "Game"
    assert parked["preview_ticket"] is None
    ticket.assert_awaited_once()
    assert ticket.await_args.args[:2] == (live.owner, "here")
    assert ticket.await_args.args[2]["hero"] is None
    message = await client.post(
        URL + "/game/away/message", json={"text": "test"}, headers=admin_headers
    )
    assert message.status_code == 409


async def test_paused_encoder_and_partial_outage(
    client, admin_headers, live, db_session, monkeypatch
):
    trans = TranscodingSessionRead.from_session(_make_session(live.owner))
    live.sessions.append(trans)
    player(
        db_session,
        live,
        is_playing=False,
        current_media_guid=UUID(trans.content_id),
        device_info={"playback_ref": playback_ref(trans.session_id)},
    )
    await db_session.commit()
    assert (await client.get(URL, headers=admin_headers)).json()["sessions"] == []
    live.games.append({"user_id": live.owner, "session_id": "game", "devices": 1})
    monkeypatch.setattr(api, "current_players", AsyncMock(side_effect=RuntimeError()))
    live.encoder.get_sessions_with_status.side_effect = RuntimeError()
    data = (await client.get(URL, headers=admin_headers)).json()
    assert set(data["unavailable"]) == {"direct", "transcodes"}
    assert [s["kind"] for s in data["sessions"]] == ["game"]


async def test_direct_stop_rechecks_playback(
    client, admin_headers, live, db_session, monkeypatch
):
    device = player(db_session, live)
    await db_session.commit()
    live.monitor.side_effect = RuntimeError()
    data = (await client.get(URL, headers=admin_headers)).json()
    assert data["unavailable"] == ["games"]
    target = URL + "/direct/" + data["sessions"][0]["session_id"]
    send = AsyncMock()
    monkeypatch.setattr(api.commands, "send_device_command", send)
    assert (await client.delete(target, headers=admin_headers)).status_code == 200
    assert (
        send.await_args.args[0] == device.guid
        and send.await_args.args[1].command == "stop"
    )
    device.current_media_guid = uuid4()
    await db_session.commit()
    assert (await client.delete(target, headers=admin_headers)).status_code == 409
    send.assert_awaited_once()


async def test_shared_game_admin_stop(client, admin_headers, live, monkeypatch):
    live.games.append({"session_id": "game1", "devices": 2, "user_id": live.owner})
    stop = AsyncMock(return_value={"status": "stopped"})
    notify = AsyncMock()
    monkeypatch.setattr(
        api.session_control,
        "get_session_record",
        AsyncMock(return_value={"user_id": live.owner}),
    )
    monkeypatch.setattr(api.session_control, "stop_session", stop)
    monkeypatch.setattr(api.session_control, "queue_sync", notify)
    monkeypatch.setattr(
        api.session_control, "release_session", AsyncMock(return_value=None)
    )
    assert (
        await client.delete(URL + "/game/game1", headers=admin_headers)
    ).status_code == 200
    assert stop.await_args.kwargs["admin"] and stop.await_args.kwargs["end"]
    assert stop.await_args.kwargs["expected_parked"] is False
    notify.assert_awaited_once_with(live.owner)
    live.games[0]["devices"] = 0
    assert (
        await client.delete(URL + "/game/game1", headers=admin_headers)
    ).status_code == 409
    stop.assert_awaited_once()
    url = URL + "/game/game1?parked=true"
    assert (await client.delete(url, headers=admin_headers)).status_code == 200
    assert stop.await_args.kwargs["expected_parked"] is True
    # A rejoin before the API recheck or in the gap before Coordinator
    # acquires the session lock must not delete the running game's record.
    stop.reset_mock()
    notify.reset_mock()
    live.games[0]["devices"] = 1
    assert (await client.delete(url, headers=admin_headers)).status_code == 409
    stop.assert_not_awaited()
    live.games[0]["devices"] = 0
    stop.side_effect = httpx.HTTPStatusError(
        "changed", request=httpx.Request("POST", "/stop"), response=httpx.Response(409)
    )
    assert (await client.delete(url, headers=admin_headers)).status_code == 409
    notify.assert_not_awaited()


async def test_controls_and_preview(
    client, admin_headers, user_headers, live, db_session, monkeypatch
):
    device = player(db_session, live, current_media_type="movie")
    await db_session.commit()
    send = AsyncMock()
    monkeypatch.setattr(api.commands, "send_device_command", send)
    row = (await client.get(URL, headers=admin_headers)).json()["sessions"][0]
    target = URL + "/player/" + row["player_id"]
    assert (
        await client.get(target + "/scene", headers=user_headers)
    ).status_code == 403
    assert (
        await client.get(target + "/scene", headers=admin_headers)
    ).status_code == 204

    async def command(**payload):
        return (
            await client.post(target, json=payload, headers=admin_headers)
        ).status_code

    assert await command(command="message", text=" ") == 422
    assert await command(command="message", text="hello") == 200
    assert send.await_args.args[1].payload == {"text": "hello"}
    assert await command(command="pause") == 200
    assert await command(command="resume") == 409
    device.is_playing = False
    device.device_info = {"playback_clock": {"media": str(device.current_media_guid)}}
    await db_session.commit()
    assert await command(command="resume") == 200
    device.current_media_guid = uuid4()
    await db_session.commit()
    assert await command(command="resume") == 409
    assert send.await_count == 3


async def test_history_excludes_pause_and_seeks(live, db_session):
    import json
    from datetime import UTC, datetime, timedelta

    from sqlalchemy import select

    from streamarr.modules.admin.models.activity_log import ActivityLog

    d = player(db_session, live)
    now = datetime.now(UTC)
    for seconds, playing in [(0, True), (5, False), (15, True)]:
        admin_playbacks.track_player(
            db_session,
            d,
            d.current_media_guid,
            playing,
            now + timedelta(seconds=seconds),
        )
    d.current_playback_position = 400
    admin_playbacks.track_player(
        db_session, d, None, False, now + timedelta(seconds=22)
    )
    await db_session.commit()
    row = await db_session.scalar(
        select(ActivityLog).where(ActivityLog.event_type == "playback.ended")
    )
    assert json.loads(row.extra_data) == {"duration_seconds": 12, "reason": "stopped"}


async def test_game_message_only_for_live_owner(
    client, live, admin_headers, user_headers, monkeypatch
):
    live.games.append({"session_id": "g", "user_id": live.owner, "devices": 1})
    manager = admin_playbacks.get_websocket_manager()
    monkeypatch.setattr(
        "streamarr.infrastructure.messaging.websocket.get_websocket_manager",
        lambda: manager,
    )
    manager.broadcast_to_resource = AsyncMock()
    path = URL + "/game/g/message"
    body = {"text": "Hello"}
    assert (await client.post(path, headers=user_headers, json=body)).status_code == 403
    assert (
        await client.post(path, headers=admin_headers, json=body)
    ).status_code == 200
    manager.broadcast_to_resource.assert_awaited_once_with(
        "user", live.owner, "game_admin_message", {"session_id": "g", "text": "Hello"}
    )
    live.games[0]["devices"] = 0
    assert (
        await client.post(path, headers=admin_headers, json=body)
    ).status_code == 409


async def test_old_heartbeat_is_not_a_live_playback(
    client, live, db_session, admin_headers
):
    from datetime import UTC, datetime, timedelta

    player(
        db_session, live, playback_updated_at=datetime.now(UTC) - timedelta(minutes=5)
    )
    await db_session.commit()
    assert (await client.get(URL, headers=admin_headers)).json()["sessions"] == []


@pytest.mark.parametrize("legacy", [False, True])
async def test_active_episode_title(client, admin_headers, live, db_session, legacy):
    show = MediaItem(guid=uuid4(), title="Example", media_type=MediaType.SHOWS)
    season = MediaItem(
        guid=uuid4(),
        title="Staffel 0",
        parent=show,
        media_type=MediaType.SHOWS if legacy else MediaType.SEASONS,
    )
    episode = MediaItem(
        guid=uuid4(),
        title="Pilot",
        sequence_number=4,
        parent=season,
        media_type=MediaType.SHOWS if legacy else MediaType.EPISODES,
    )
    db_session.add_all([show, season, episode])
    trans = TranscodingSessionRead.from_session(_make_session(live.owner))
    live.sessions.append(
        trans.model_copy(
            update={"content_id": str(episode.guid), "content_title": "Pilot"}
        )
    )
    for ref in (trans.session_id, "direct"):
        player(
            db_session,
            live,
            current_media_guid=episode.guid,
            current_media_title="Pilot",
            current_media_type="episode",
            device_info={"playback_ref": playback_ref(ref)},
        )
    player(db_session, live, current_media_title="Song")
    await db_session.commit()
    response = await client.get(URL, headers=admin_headers)
    assert response.status_code == 200
    assert sorted(row["content_title"] for row in response.json()["sessions"]) == [
        "Example · S00E04 · Pilot",
        "Example · S00E04 · Pilot",
        "Song",
    ]


async def test_episode_without_season_and_movie(db_session):
    show = MediaItem(guid=uuid4(), title="Example", media_type=MediaType.SHOWS)
    episode = MediaItem(
        guid=uuid4(), title="Pilot", parent=show, media_type=MediaType.EPISODES
    )
    movie = MediaItem(guid=uuid4(), title="Original", media_type=MediaType.MOVIES)
    db_session.add_all([show, episode, movie])
    rows = [
        {"content_id": str(episode.guid), "content_title": "Example · Pilot"},
        {"content_id": str(movie.guid), "content_title": "Localized"},
    ]
    await db_session.commit()
    await admin_playbacks.media_details(db_session, rows)
    assert rows[0]["content_title"] == "Example · Pilot"
    assert rows[1]["content_title"] == "Localized"


async def test_companion_only_merges_exact_encoder_and_stops_separately(
    client, admin_headers, live, db_session, monkeypatch
):
    trans = TranscodingSessionRead.from_session(_make_session(live.owner))
    live.sessions.append(trans)
    show = MediaItem(guid=uuid4(), title="Example", media_type=MediaType.SHOWS)
    episode = MediaItem(
        guid=UUID(trans.content_id),
        title="Pilot",
        parent=show,
        media_type=MediaType.EPISODES,
    )
    db_session.add_all([show, episode])
    await db_session.commit()
    media = {
        "guid": trans.content_id,
        "kind": "episode",
        "position": 40,
        "duration": 120,
        "playback_id": str(uuid4()),
        "encoder_ref": playback_ref(trans.session_id),
    }
    live.games.append(
        {
            "user_id": live.owner,
            "session_id": "g",
            "devices": 2,
            "title": "Game",
            "companion": media,
        }
    )
    stop = AsyncMock()
    monkeypatch.setattr(api, "request_companion_stop", stop)
    data = (await client.get(URL, headers=admin_headers)).json()
    assert data["active_count"] == 2
    pip = next(r for r in data["sessions"] if r["kind"] == "pip")
    assert pip["content_title"] == "Example · Pilot"
    assert pip["position"] == 40 and pip["duration"] == 120
    assert pip["game_title"] == "Game" and pip["can_stop"]
    assert media["encoder_ref"] not in str(data)
    path = URL + "/pip/" + pip["session_id"]
    scene = AsyncMock(return_value=api.Response(b"frame", media_type="image/jpeg"))
    monkeypatch.setattr(api.scene_preview, "video_scene_response", scene)
    result = await client.get(path + "/scene", headers=admin_headers)
    assert result.content == b"frame"
    assert scene.await_args.args[1:] == (episode.guid, 40)
    assert (await client.delete(path, headers=admin_headers)).status_code == 200
    stop.assert_awaited_once_with("g", media["playback_id"], media["guid"])
    media.pop("playback_id")
    media.pop("encoder_ref")
    assert (await client.get(path + "/scene", headers=admin_headers)).status_code == 409
    scene.assert_awaited_once()
    assert (await client.delete(path, headers=admin_headers)).status_code == 409
    data = (await client.get(URL, headers=admin_headers)).json()
    assert data["active_count"] == 3
    assert not next(r for r in data["sessions"] if r["kind"] == "pip")["can_stop"]
    live.games[0]["devices"] = 0
    assert (await client.get(URL, headers=admin_headers)).json()["active_count"] == 1
    live.encoder.terminate_session.assert_not_awaited()
