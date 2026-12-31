"""End-to-end personal tools on the real Streamable HTTP transport."""

from contextlib import asynccontextmanager

import pytest
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from streamarr.core.config import settings
from streamarr.modules.mcp.routes.mcp_server import mcp_lifespan
from streamarr.runtime.api import app

from .test_media_api import _create_library, _create_media_item

pytestmark = pytest.mark.usefixtures("mcp_enabled")


@pytest.fixture
def assistant(client, admin_headers, monkeypatch):
    monkeypatch.setattr(settings, "app_url", "https://test")

    @asynccontextmanager
    async def connect(owner, *grants):
        response = await client.post(
            "/api/api-keys",
            headers=admin_headers,
            json={
                "name": "Test",
                "scope": "mcp",
                "user_guid": str(owner.guid),
                "mcp_permissions": list(grants),
            },
        )
        assert response.status_code == 201
        key = response.json()
        assert set(key["mcp_permissions"]) == set(grants)
        client.headers.update({"Authorization": "Bearer " + key["key"]})
        try:
            async with (
                mcp_lifespan(app),
                streamable_http_client("https://test/api/mcp", http_client=client) as (
                    read,
                    write,
                    _,
                ),
                ClientSession(read, write) as session,
            ):
                await session.initialize()
                yield session
        finally:
            client.headers.pop("Authorization", None)

    return connect


async def call(session, tool, **params):
    result = await session.call_tool(tool, params)
    assert not result.isError, (tool, result.content)
    return result.structuredContent


async def test_scope_and_explicit_confirmation(
    assistant, test_superuser, client, admin_headers
):
    for scope in ("api", "mcp"):
        response = await client.post(
            "/api/api-keys",
            headers=admin_headers,
            json={
                "name": "Refuse",
                "scope": scope,
                "mcp_permissions": ["admin" if scope == "mcp" else "games"],
            },
        )
        assert response.status_code == 422
    async with assistant(test_superuser, "downloads") as session:
        tools = {t.name for t in (await session.list_tools()).tools}
        assert "download_on_demand" in tools and "create_group" not in tools
        assert (await session.call_tool("create_group", {"name": "No"})).isError
        denied = await session.call_tool(
            "download_on_demand", {"guid": str(test_superuser.guid)}
        )
        assert denied.isError and "confirm" in str(denied.content)
        assert (
            await session.call_tool(
                "download_on_demand",
                {"guid": str(test_superuser.guid), "confirmed": "yes"},
            )
        ).isError


async def test_download_obeys_account_time_budget(
    assistant, test_user, db_session, task_outbox
):
    from datetime import UTC, datetime, timedelta

    from streamarr.modules.users.services.library_usage import record_usage

    test_user.library_rules = {
        "movies": {
            "time": {
                "budgets": [{"minutes": 1, "period": "rolling", "period_minutes": 120}]
            }
        }
    }
    movie = await _create_media_item(db_session, title="Accessible catalog entry")
    now = datetime.now(UTC)
    await record_usage(
        db_session, test_user.guid, {"movies": (now - timedelta(seconds=70), now)}
    )
    await db_session.commit()
    async with assistant(test_user, "downloads") as session:
        task_outbox.reset_mock()
        result = await session.call_tool(
            "download_on_demand", {"guid": str(movie.guid), "confirmed": True}
        )
        assert result.isError
        assert movie.title not in str(result.content)
        task_outbox.assert_not_awaited()


@pytest.mark.parametrize("offer", ["missing", "web", "cam"])
async def test_confirmed_download_uses_the_playback_dispatch(
    assistant, test_user, db_session, task_outbox, offer
):
    from streamarr.infrastructure.messaging.broker import broker
    from streamarr.modules.acquisition import tasks
    from streamarr.modules.acquisition.services.quality_profile import default_profile
    from streamarr.modules.downloads.clients.base import PLAY_NOW
    from streamarr.modules.downloads.tasks import add_download
    from streamarr.modules.media.models.media import MediaRelease, MediaType
    from streamarr.modules.playback.queries import current_download
    from streamarr.modules.settings.services.store import SettingsService

    from .test_downloads_api import _create_downloader, _create_movie_with_release_link

    if offer == "missing":
        movie = await _create_media_item(db_session)
    else:
        await _create_downloader(db_session)
        movie, link = await _create_movie_with_release_link(db_session)
        release = await db_session.get(MediaRelease, link.media_release_guid)
        release.release_metadata = {"resolution": "1080p", "source": offer}
        if offer == "cam":
            profile = default_profile(MediaType.MOVIES)
            next(q for q in profile.items if q.id == "cam").allowed = True
            release.title = "Fixture.1080p.CAM"
            await SettingsService(db_session).set(
                "quality.profile.movies", profile.model_dump(mode="json")
            )
        await db_session.commit()
    await SettingsService(db_session).set(
        "plugin.movies.enable_on_demand_downloads", True
    )
    async with assistant(test_user, "downloads") as session:
        task_outbox.reset_mock()
        result = await call(
            session, "download_on_demand", guid=str(movie.guid), confirmed=True
        )
        if offer == "cam":
            assert result == {
                "status": "confirm_quality",
                "quality_warning": {
                    "source_id": str(release.guid),
                    "kind": "cam",
                    "download": True,
                },
            }
            task_outbox.assert_not_awaited()
            result = await call(
                session,
                "download_on_demand",
                guid=str(movie.guid),
                confirmed=True,
                confirmed_quality=result["quality_warning"]["source_id"],
            )
        task_outbox.assert_awaited_once()
        message = broker.formatter.loads(task_outbox.await_args.args[0].message)
        if offer != "missing":
            assert result["status"] == "downloading"
            assert message.task_name == add_download.task_name
            job = await current_download(db_session, movie.guid)
            assert job.priority == PLAY_NOW
            assert message.args == [str(link.guid), str(test_user.guid), str(job.guid)]
        else:
            assert result["status"] == "searching"
            assert message.task_name == tasks.search_media_item_releases.task_name
            assert message.args == [str(movie.guid), str(test_user.guid)]


async def test_download_honors_request_mode(
    assistant, test_superuser, db_session, task_outbox
):
    from streamarr.modules.settings.services.store import SettingsService

    movie = await _create_media_item(db_session)
    await SettingsService(db_session).set(
        "plugin.movies.enable_on_demand_downloads", False
    )
    async with assistant(test_superuser, "downloads") as session:
        task_outbox.reset_mock()
        result = await call(
            session, "download_on_demand", guid=str(movie.guid), confirmed=True
        )
        assert result == {"status": "request_required"}
        task_outbox.assert_not_awaited()


async def test_group_lifecycle_requires_confirmation_for_host(assistant, test_user):
    async with assistant(test_user, "groups") as session:
        group = await call(session, "create_group", name="Evening")
        guid = group["guid"]
        assert group["host"] and "party_code" not in group
        directory = await call(session, "list_groups")
        assert any(p["guid"] == guid for p in directory["parties"])
        assert "party_code" not in str(directory)
        state = await call(session, "group_status", group_guid=guid)
        assert state["can_control"]
        seek = await call(
            session,
            "control_group",
            group_guid=guid,
            action="seek",
            position_seconds=25,
        )
        assert seek["position_seconds"] == pytest.approx(25, abs=1)
        assert (await session.call_tool("leave_group", {"group_guid": guid})).isError
        assert (await call(session, "leave_group", group_guid=guid, confirm_end=True))[
            "ended"
        ]


async def test_playlist_and_history(assistant, db_session, test_user):
    lib = await _create_library(db_session)
    item = await _create_media_item(db_session, title="Spring", library_guid=lib.guid)
    guid = str(item.guid)
    async with assistant(test_user, "activity", "organize", "requests") as session:
        assert (await call(session, "viewing_history_page"))["total"] == 0
        assert (await call(session, "continue_watching"))["items"] == []
        assert (await call(session, "next_up"))["items"] == []
        assert (await call(session, "my_requests"))["items"] == []
        assert (await call(session, "my_issues"))["items"] == []
        assert (await call(session, "media_navigation", guid=guid))["markers"] == []
        assert (await call(session, "browse_children", guid=guid))["items"] == []
        playlist = await call(session, "create_playlist", name="A playlist")
        assert any(
            row["guid"] == playlist["guid"]
            for row in (await call(session, "my_lists"))["items"]
        )
        entry = await call(
            session, "add_to_playlist", playlist_guid=playlist["guid"], guid=guid
        )
        page = await call(session, "list_entries", list_guid=playlist["guid"])
        assert page["items"][0]["guid"] == guid
        assert (
            await call(
                session,
                "remove_from_playlist",
                playlist_guid=playlist["guid"],
                entry_guid=entry["entry_guid"],
                confirmed=True,
            )
        )["removed"]
        spec = next(
            t for t in (await session.list_tools()).tools if t.name == "set_media_state"
        )
        assert "liked" not in spec.inputSchema["properties"]
        assert "recommendation_hidden" in spec.inputSchema["properties"]
        for hidden in (True, False):
            state = await call(
                session, "set_media_state", guid=guid, recommendation_hidden=hidden
            )
            assert "is_liked" not in state
            assert state["is_recommendation_hidden"] == hidden
            current = await call(session, "media_state", guid=guid)
            assert current["is_recommendation_hidden"] == hidden
            assert "is_liked" not in current
        assert (await call(session, "set_media_state", guid=guid, played=True))[
            "is_played"
        ]
        assert (await call(session, "viewing_history_page"))["total"] == 1


async def test_devices_use_the_existing_owner_only_dispatch_and_playback_tools(
    assistant, test_superuser, test_user, db_session, monkeypatch, tmp_path
):
    from datetime import UTC, datetime

    from streamarr.infrastructure.messaging import websocket
    from streamarr.modules.media.models.media import MediaFile

    from .test_devices_api import (
        _command_origins,
        _create_device,
        _FakeRemoteControlManager,
    )

    own = await _create_device(db_session, test_superuser, "private-a")
    other = await _create_device(db_session, test_superuser, "private-b")
    foreign = await _create_device(db_session, test_user, "foreign")
    library = await _create_library(db_session)
    media = await _create_media_item(db_session, library_guid=library.guid)
    unready = await _create_media_item(
        db_session, library_guid=library.guid, title="Not here"
    )
    own.name = "Living room"
    own.is_playing = True
    own.current_media_type = "movie"
    own.current_playback_position = 73
    own.current_playback_duration = 890
    own.current_media_guid = media.guid
    own.device_info = {"queue_state": {"items": [{"media_guid": str(media.guid)}]}}
    path = tmp_path / "test.mkv"
    path.write_bytes(b"fixture")
    db_session.add(MediaFile(media_item_guid=media.guid, file_path=str(path)))
    await db_session.commit()
    manager = _FakeRemoteControlManager(
        active_sessions=[
            {
                "user_id": str(d.user_id),
                "device_id": d.device_id,
                "connected_at": datetime.now(UTC),
                "last_seen_at": datetime.now(UTC),
            }
            for d in (own, other, foreign)
        ]
    )
    monkeypatch.setattr(websocket, "get_websocket_manager", lambda: manager)
    async with assistant(test_superuser, "activity", "control") as session:
        found = await call(session, "my_devices")
        assert {d["device_guid"] for d in found["items"]} == {
            str(own.guid),
            str(other.guid),
        }
        active = await call(session, "active_playbacks")
        assert len(active["items"]) == 1
        assert active["items"][0]["position_seconds"] == 73
        assert "user_email" not in str(active) and "private-a" not in str(active)
        queue = await call(session, "playback_queue", device_guid=str(own.guid))
        assert queue["items"][0]["media_guid"] == str(media.guid)
        for arguments in [
            {"device_guid": str(foreign.guid), "action": "pause"},
            {"device_guid": str(own.guid), "action": "message"},
            {"device_guid": str(own.guid), "action": "volume", "volume": 1.1},
        ]:
            assert (await session.call_tool("control_playback", arguments)).isError
        assert (
            await session.call_tool(
                "play_on_device",
                {"device_guid": str(own.guid), "guid": str(unready.guid)},
            )
        ).isError
        assert not manager.calls
        await call(
            session,
            "control_playback",
            device_guid=str(own.guid),
            action="seek",
            seconds=91,
        )
        assert manager.calls[-1]["payload"] == {"position": 91}
        assert await _command_origins(db_session, own) == [{"channel": "mcp"}]
        await call(
            session,
            "playback_options",
            device_guid=str(own.guid),
            options={"subtitle_track": -1},
        )
        assert manager.calls[-1]["payload"] == {"subtitle_track": -1}
        await call(
            session,
            "play_on_device",
            device_guid=str(other.guid),
            guid=str(media.guid),
            start_seconds=75,
        )
        assert (
            manager.calls[-1]["command"] == "play_command"
            and manager.calls[-1]["payload"]["start_position_seconds"] == 75
        )
        await call(
            session,
            "transfer_playback",
            source_guid=str(own.guid),
            target_guid=str(other.guid),
        )
        assert manager.calls[-1]["command"] == "receive_playback"
        assert manager.calls[-1]["payload"]["source_device_id"] == own.device_id
        assert len(manager.calls) == 4


@pytest.fixture
async def connected_game(test_superuser, db_session, monkeypatch):
    from streamarr.modules.gaming.services import session_updates
    from streamarr.modules.gaming.services.game_input import SessionGesture
    from streamarr.modules.media.models.media import AvailabilityStatus, MediaType

    gestures = []

    async def send(gesture, owner, session_id):
        assert owner == str(test_superuser.guid)
        assert session_id == "mine"
        gestures.append(gesture.wire())
        return True

    monkeypatch.setattr(SessionGesture, "send", send)
    game = await _create_media_item(
        db_session,
        title="Private game",
        media_type=MediaType.GAMES,
        availability_status=AvailabilityStatus.AVAILABLE,
    )
    card = {
        "session_id": "mine",
        "media_id": str(game.guid),
        "devices": 1,
        "preview": "thumbnail",
    }

    async def cards(owner, *, previews):
        assert owner == str(test_superuser.guid)
        assert not previews
        return [dict(card)], []

    monkeypatch.setattr(session_updates, "owned_sessions", cards)
    return card, gestures


async def test_game_companion_requires_games_and_activity(
    assistant, test_superuser, db_session, connected_game
):
    from streamarr.modules.media.models.media import MediaType

    show = await _create_media_item(
        db_session, title="Series", media_type=MediaType.SHOWS
    )
    season = await _create_media_item(
        db_session,
        media_type=MediaType.SEASONS,
        parent_guid=show.guid,
        sequence_number=2,
    )
    episode = await _create_media_item(
        db_session,
        title="Pilot",
        media_type=MediaType.EPISODES,
        parent_guid=season.guid,
        sequence_number=4,
    )
    card, _ = connected_game
    card["context"] = {
        "resolution": "1920x1080",
        "media_age_seconds": 2,
        "media": {
            "guid": str(episode.guid),
            "kind": "episode",
            "paused": False,
            "position": 776.5,
            "duration": 2300,
            "show": "Untrusted title",
            "episode": 99,
            "playback_id": "private",
            "encoder_ref": "private",
        },
    }
    for grants in (
        ("games", "control"),
        ("game_input", "activity"),
        ("game_keyboard_mouse", "activity"),
        ("game_images", "activity"),
    ):
        async with assistant(test_superuser, *grants) as session:
            (game,) = (await call(session, "my_game_sessions"))["items"]
            assert game["title"] == "Private game"
            assert "companion" not in game and str(episode.guid) not in str(game)

    async with assistant(test_superuser, "games", "activity") as session:
        (game,) = (await call(session, "my_game_sessions"))["items"]
        assert game["companion"] == {
            "media_guid": str(episode.guid),
            "media_type": "EPISODES",
            "title": "Pilot",
            "show_title": "Series",
            "season": 2,
            "episode": 4,
            "state": "playing",
            "position_seconds": 776.5,
            "duration_seconds": 2300,
        }
        assert "context" not in game and "private" not in str(game)


async def test_game_companion_follows_current_playback_and_access(
    assistant, test_user, test_user2, db_session, monkeypatch
):
    from streamarr.modules.gaming.services import coordinator
    from streamarr.modules.media.models.media import MediaType

    test_user.parental_max_age = 12
    test_user.allowed_libraries = ["games", "movies", "music"]
    game = await _create_media_item(db_session, media_type=MediaType.GAMES, min_age=6)
    movie = await _create_media_item(db_session, min_age=6)
    blocked = await _create_media_item(db_session, min_age=16)
    song = await _create_media_item(db_session, media_type=MediaType.SONGS)
    card = {
        "session_id": "mine",
        "runner_id": "default",
        "title": game.title,
        "devices": 1,
    }
    media = {"guid": str(movie.guid), "kind": "movie", "paused": False, "position": 9}

    async def snapshots(owner, scope):
        assert owner == str(test_user.guid) and scope == "coordinator:list"
        return [card, card | {"session_id": "other"}], {}, set()

    monkeypatch.setattr(coordinator, "_game_snapshots", snapshots)
    for sid, owner in (("mine", test_user), ("other", test_user2)):
        await coordinator.record_session(
            user_id=str(owner.guid), session_id=sid, media_id=str(game.guid)
        )
        await coordinator.update_session_context(sid, {"media": media})
    async with assistant(test_user, "games", "activity") as session:

        async def current(**updates):
            await coordinator.update_session_context("mine", updates)
            (row,) = (await call(session, "my_game_sessions"))["items"]
            assert row["session_id"] == "mine"
            return row.get("companion")

        assert (await current())["media_guid"] == str(movie.guid)
        track = await current(media=media | {"guid": str(song.guid), "kind": "song"})
        assert track["media_type"] == "SONGS" and track["duration_seconds"] is None
        assert await current(media_updated_at=1) is None
        assert await current(media=None) is None
        for change in (
            {"guid": str(blocked.guid)},
            {"guid": "invalid"},
            {"kind": "episode"},
            {"parked": True},
            {"paused": True},
        ):
            assert await current(media=media | change) is None
        card["parked"] = True
        assert await current(media=media) is None
        card.update(parked=False, devices=0)
        assert await current() is None
        card["devices"] = 1
        test_user.allowed_libraries = ["games"]
        await db_session.commit()
        assert await current(media=media) is None


async def test_game_image_and_input_are_independent_scoped_permissions(
    assistant, test_superuser, connected_game, monkeypatch
):
    import base64
    import io
    from unittest.mock import AsyncMock

    from PIL import Image

    from streamarr.modules.gaming.services import coordinator

    card, gestures = connected_game
    buffer = io.BytesIO()
    Image.effect_noise((5120, 1440), 50).save(buffer, "JPEG")
    assert len(buffer.getvalue()) > 1024 * 1024
    jpeg = base64.b64encode(buffer.getvalue()).decode()
    snapshot = AsyncMock(return_value=buffer.getvalue())
    monkeypatch.setattr(coordinator, "snapshot_frame", snapshot)
    command = {"session_id": "mine", "buttons": ["Up"]}
    keyboard = {"session_id": "mine", "keys": ["ShiftLeft", "KeyW"]}
    async with assistant(test_superuser, "games", "control") as session:
        tools = {t.name for t in (await session.list_tools()).tools}
        assert "game_snapshot" not in tools and "send_game_input" not in tools
        assert (
            await session.call_tool("game_snapshot", {"session_id": "mine"})
        ).isError
        assert (await session.call_tool("send_game_input", command)).isError
    async with assistant(test_superuser, "game_images") as session:
        assert jpeg not in str(await call(session, "my_game_sessions"))
        assert (
            await session.call_tool("game_snapshot", {"session_id": "other"})
        ).isError
        snapshot.assert_not_awaited()
        assert (await session.call_tool("send_game_input", command)).isError
        image = await session.call_tool("game_snapshot", {"session_id": "mine"})
        assert not image.isError and len(image.content) == 1
        assert image.content[0].type == "image"
        assert (
            image.content[0].mimeType == "image/jpeg" and image.content[0].data == jpeg
        )
        assert image.structuredContent is None
        snapshot.assert_awaited_once_with(str(test_superuser.guid), "mine")
        snapshot.return_value = None
        assert (
            await session.call_tool("game_snapshot", {"session_id": "mine"})
        ).isError
    async with assistant(test_superuser, "game_input") as session:
        tools = {t.name for t in (await session.list_tools()).tools}
        assert "send_game_keyboard_mouse" not in tools
        assert (await session.call_tool("send_game_keyboard_mouse", keyboard)).isError
        assert (
            "my_game_sessions" in tools
            and "game_snapshot" not in tools
            and "end_game" not in tools
        )
        for change in [
            {"duration_ms": 301},
            {"duration_ms": 0},
            {"buttons": ["KeyW"]},
            {"session_id": "other"},
            {"buttons": ["Up", "Down"]},
        ]:
            assert (
                await session.call_tool("send_game_input", command | change)
            ).isError
        card["devices"] = 0
        assert (await session.call_tool("send_game_input", command)).isError
        assert not gestures
        card["devices"] = 1
        result = await call(session, "send_game_input", **command)
        assert result["status"] == "released"
        assert gestures[-1] == {
            "buttons": [12],
            "sticks": [0, 0, 0, 0],
            "duration_ms": 120,
        }
        await call(
            session,
            "send_game_input",
            session_id="mine",
            buttons=["LT", "RT", "Left", "Xbox"],
            left_stick={"y": -1},
            right_stick={"x": 0.6, "y": 0.4},
            duration_ms=300,
        )
        assert gestures[-1] == {
            "buttons": [6, 7, 14, 16],
            "sticks": [0, -1, 0.6, 0.4],
            "duration_ms": 300,
        }
        await call(
            session, "send_game_input", session_id="mine", right_stick={"x": -0.5}
        )
        assert gestures[-1] == {
            "buttons": [],
            "sticks": [0, 0, -0.5, 0],
            "duration_ms": 120,
        }


async def test_text_is_one_private_keyboard_action_without_submit(
    assistant, test_superuser, connected_game
):
    card, gestures = connected_game
    requested = {"session_id": "mine", "text": "/g moin"}
    async with assistant(test_superuser, "game_input", "games") as session:
        assert "send_game_text" not in {
            t.name for t in (await session.list_tools()).tools
        }
        assert (await session.call_tool("send_game_text", requested)).isError
    async with assistant(test_superuser, "game_keyboard_mouse") as session:
        tools = {t.name: t for t in (await session.list_tools()).tools}
        spec = tools["send_game_text"].inputSchema
        assert set(spec["properties"]) == {"session_id", "text"}
        assert spec["properties"]["text"]["maxLength"] == 200
        assert (
            await session.call_tool(
                "send_game_text", {**requested, "session_id": "other"}
            )
        ).isError
        card["devices"] = 0
        assert (await session.call_tool("send_game_text", requested)).isError
        card["devices"] = 1
        assert not gestures
        result = await call(session, "send_game_text", **requested)
        assert result == {
            "session_id": "mine",
            "status": "typed",
            "characters": 7,
            "submitted": False,
        }
        assert gestures == [{"text": "/g moin"}]
        result = await call(
            session, "send_game_text", session_id="mine", text=" Grüße  "
        )
        assert result["characters"] == 8
        assert gestures[-1] == {"text": " Grüße  "}
        assert "Grüße" not in str(result)


async def test_mcp_text_rejects_non_printable_lines_without_echo(
    assistant, test_superuser, connected_game
):
    _, gestures = connected_game
    async with assistant(test_superuser, "game_keyboard_mouse") as session:
        for line in [
            "",
            "private\nline",
            "private\tline",
            "private\u2028line",
            "private" * 29,
            42,
        ]:
            result = await session.call_tool(
                "send_game_text", {"session_id": "mine", "text": line}
            )
            assert result.isError and "private" not in str(result)
    assert not gestures


async def test_keyboard_mouse_input_is_owner_bound_and_separate(
    assistant, test_superuser, connected_game
):
    card, gestures = connected_game
    command = {"session_id": "mine", "buttons": ["Up"]}
    keyboard = {"session_id": "mine", "keys": ["ShiftLeft", "KeyW"]}
    async with assistant(test_superuser, "game_keyboard_mouse") as session:
        tools = {t.name for t in (await session.list_tools()).tools}
        assert {"my_game_sessions", "send_game_keyboard_mouse"} <= tools
        assert not {"send_game_input", "game_snapshot", "end_game"} & tools
        assert (await session.call_tool("send_game_input", command)).isError
        for change in [
            {"session_id": "other"},
            {"keys": ["KeyA", "KeyA"]},
            {"mouse": {"x": 0.1}},
            {"duration_ms": 301},
        ]:
            assert (
                await session.call_tool("send_game_keyboard_mouse", keyboard | change)
            ).isError
        card["devices"] = 0
        assert (await session.call_tool("send_game_keyboard_mouse", keyboard)).isError
        assert not gestures
        card["devices"] = 1
        result = await call(session, "send_game_keyboard_mouse", **keyboard)
        assert result == {
            "session_id": "mine",
            "status": "released",
            "duration_ms": 120,
        }
        assert gestures[-1] == {"keys": keyboard["keys"], "duration_ms": 120}
        await call(
            session,
            "send_game_keyboard_mouse",
            session_id="mine",
            mouse={"buttons": ["left", "right"], "x": 0, "y": 0.5},
            duration_ms=50,
        )
        assert gestures[-1]["mouse"]["buttons"] == [0, 2]
        assert gestures[-1]["mouse"]["x"] == 0
        assert gestures[-1]["duration_ms"] == 50
        await call(
            session,
            "send_game_keyboard_mouse",
            **keyboard,
            mouse={"dx": -8, "wheel_y": 100},
            duration_ms=300,
        )
        assert gestures[-1]["mouse"]["wheel_y"] == 100
        assert gestures[-1]["mouse"]["dx"] == -8
        assert gestures[-1]["keys"] == keyboard["keys"]


@pytest.mark.parametrize(
    "data",
    [
        {},
        {"keys": []},
        {"keys": ["A B"]},
        {"keys": ["KeyA"] * 5},
        {"keys": ["KeyA"], "repeat": 10},
        {"keys": ["KeyA"], "duration_ms": True},
        {"mouse": {}},
        {"mouse": {"buttons": ["left", "left"]}},
        {"mouse": {"buttons": ["unknown"]}},
        {"mouse": {"x": 0}},
        {"mouse": {"x": 0.5, "y": 0.5, "dy": 1}},
        {"mouse": {"x": 1.01, "y": 0.5}},
        {"mouse": {"x": 0, "y": float("nan")}},
        {"mouse": {"dx": -2049}},
        {"mouse": {"wheel_y": 601}},
        {"mouse": {"dx": True}},
        {"mouse": {"dx": "30"}},
        {"mouse": {"type": "key"}},
    ],
)
def test_keyboard_mouse_rejects_unbounded_or_ambiguous_gestures(data):
    from pydantic import ValidationError

    from streamarr.modules.gaming.services.game_input import KeyboardMouseInput

    with pytest.raises(ValidationError):
        KeyboardMouseInput.model_validate(data)


@pytest.mark.parametrize(
    "data",
    [
        {},
        {"buttons": []},
        {"buttons": ["A", "A"]},
        {"buttons": ["Up", "Down"]},
        {"buttons": ["Right", "Left"]},
        {"buttons": ["LT", "RT", "X", "Y", "A"]},
        {"buttons": ["Alt"]},
        {"buttons": ["X"], "duration_ms": 301},
        {"buttons": ["X"], "duration_ms": 49},
        {"buttons": ["Xbox"], "repeat": 10},
        {"left_stick": {}},
        {"left_stick": {"y": 1.1}},
        {"left_stick": {"x": True}},
        {"right_stick": {"x": "0.5"}},
        {"right_stick": {"y": float("nan")}},
        {"right_stick": {"x": 1, "z": 0}},
        {"right_stick": {"x": -1.01}},
    ],
)
def test_game_input_is_one_bounded_controller_gesture(data):
    from pydantic import ValidationError

    from streamarr.modules.gaming.services.game_input import GameInput

    with pytest.raises(ValidationError):
        GameInput.model_validate(data)


async def test_snapshot_is_owner_scoped_bounded_and_never_redirects(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock

    import httpx

    from streamarr.modules.gaming.services import coordinator

    sid = "1234567890abcdef"
    host = SimpleNamespace(
        url="https://runner.example", token=Mock(return_value="ticket")
    )
    resolve = AsyncMock(return_value=host)
    monkeypatch.setattr(coordinator, "session_host", resolve)
    monkeypatch.setattr(coordinator, "_SNAPSHOT_LIMIT", 65536)
    assert await coordinator.snapshot_frame("owner", "../bad") is None
    resolve.assert_not_called()
    image = b"\xff\xd8\xff" + b"x" * 65531 + b"\xff\xd9"
    response = httpx.Response(
        200, headers={"content-type": "image/jpeg"}, content=image
    )

    def handle(request):
        assert request.method == "GET"
        assert str(request.url) == f"https://runner.example/api/snapshot/{sid}"
        assert request.headers["Authorization"] == "Bearer ticket"
        return response

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        get_client = AsyncMock(return_value=client)
        monkeypatch.setattr(coordinator, "get_pinned_async_client", get_client)
        assert await coordinator.snapshot_frame("owner", sid) == image
        resolve.assert_awaited_once_with(sid)
        get_client.assert_awaited_once_with("runner.example", runner=True)
        host.token.assert_called_once_with(
            "owner", f"coordinator:snapshot:{sid}", minutes=1
        )
        for response in [
            httpx.Response(307, headers={"location": "https://other.example/"}),
            httpx.Response(403),
            httpx.Response(200, headers={"content-type": "text/plain"}, content=image),
            httpx.Response(200, headers={"content-type": "image/jpeg"}, content=b"bad"),
            httpx.Response(
                200, headers={"content-type": "image/jpeg"}, content=image[:-1]
            ),
            httpx.Response(
                200, headers={"content-type": "image/jpeg"}, content=image + b"\xff\xd9"
            ),
        ]:
            assert await coordinator.snapshot_frame("owner", sid) is None
            assert response.is_closed


async def test_controller_only_uses_the_owning_host_and_does_not_retry(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock

    from streamarr.modules.gaming.services import game_input

    session_id = "1234567890abcdef"
    host = SimpleNamespace(
        url="https://runner.example", token=Mock(return_value="ticket")
    )
    resolve = AsyncMock(return_value=host)
    monkeypatch.setattr(game_input.coordinator, "session_host", resolve)
    client = AsyncMock()
    client.post.return_value = SimpleNamespace(
        status_code=200, json=lambda: {"status": "released"}
    )
    constructor = Mock(return_value=AsyncMock())
    constructor.return_value.__aenter__.return_value = client
    monkeypatch.setattr(game_input, "httpx", SimpleNamespace(AsyncClient=constructor))
    gesture = game_input.GameInput(buttons=["Xbox"])
    assert not await gesture.send("owner", "../bad")
    resolve.assert_not_called()
    assert await gesture.send("owner", session_id)
    resolve.assert_awaited_once_with(session_id)
    host.token.assert_called_once_with(
        "owner", f"coordinator:input:{session_id}", minutes=1
    )
    client.post.assert_awaited_once_with(
        "https://runner.example/api/input/" + session_id,
        headers={"Authorization": "Bearer ticket"},
        json={"buttons": [16], "sticks": [0, 0, 0, 0], "duration_ms": 120},
    )
    client.post.return_value = SimpleNamespace(status_code=409)
    assert not await gesture.send("owner", session_id)
    assert client.post.await_count == 2
    client.post.return_value = SimpleNamespace(
        status_code=200, json=lambda: {"status": "released"}
    )
    assert await game_input.KeyboardMouseInput(keys=["Escape"]).send(
        "owner", session_id
    )
    host.token.assert_called_with(
        "owner", f"coordinator:keyboard-mouse:{session_id}", minutes=1
    )
    client.post.assert_called_with(
        "https://runner.example/api/keyboard-mouse/" + session_id,
        headers={"Authorization": "Bearer ticket"},
        json={"keys": ["Escape"], "duration_ms": 120},
    )
    line = game_input.GameTextInput(text="/g moin")
    assert "moin" not in repr(line)
    client.post.reset_mock()
    client.post.return_value = SimpleNamespace(
        status_code=200, json=lambda: {"status": "typed", "characters": 7}
    )
    assert await line.send("owner", session_id)
    host.token.assert_called_with(
        "owner", f"coordinator:keyboard-mouse:{session_id}", minutes=1
    )
    client.post.assert_awaited_once_with(
        "https://runner.example/api/keyboard-mouse/" + session_id,
        headers={"Authorization": "Bearer ticket"},
        json={"text": "/g moin"},
    )
    client.post.return_value = SimpleNamespace(
        status_code=200, json=lambda: {"status": "typed", "characters": 2}
    )
    assert not await line.send("owner", session_id)
    client.post.return_value = SimpleNamespace(status_code=422)
    with pytest.raises(game_input.UnsupportedGameText):
        await line.send("owner", session_id)
    client.post.return_value = SimpleNamespace(status_code=409)
    assert not await line.send("owner", session_id)
    assert client.post.await_count == 4


async def test_remote_game_uses_display_or_advertised_size_and_binds_video(
    assistant, test_superuser, db_session, monkeypatch
):
    from unittest.mock import AsyncMock

    from streamarr.infrastructure.messaging import websocket
    from streamarr.modules.gaming.services import session_updates
    from streamarr.modules.media.models.media import AvailabilityStatus, MediaType

    from .test_devices_api import _create_device, _FakeRemoteControlManager

    manager = _FakeRemoteControlManager()
    monkeypatch.setattr(websocket, "get_websocket_manager", lambda: manager)
    monkeypatch.setattr(
        session_updates, "owned_sessions", AsyncMock(return_value=([], []))
    )
    device = await _create_device(db_session, test_superuser, "game-client")
    game = await _create_media_item(
        db_session,
        title="Installed game",
        media_type=MediaType.GAMES,
        availability_status=AvailabilityStatus.AVAILABLE,
    )
    video = await _create_media_item(db_session, title="Paused movie")
    sizes = ["auto", "2560x1440", "side-by-side"]
    device.device_info = {"capabilities": {"game_resolutions": sizes}}
    device.current_media_guid = video.guid
    device.current_media_type = "movie"
    device.is_playing = False
    await db_session.commit()
    args = {"game_guid": str(game.guid), "device_guid": str(device.guid)}
    async with assistant(test_superuser, "games") as session:
        assert (await session.call_tool("play_game", args)).isError
    async with assistant(test_superuser, "activity", "games", "control") as session:
        items = (await call(session, "my_devices"))["items"]
        assert items[0]["game_resolutions"] == sizes
        for size in ["2560x1441", "arbitrary", "0x0", "9999x9999"]:
            assert (
                await session.call_tool("play_game", args | {"resolution": size})
            ).isError
        assert not manager.calls
        result = await call(session, "play_game", **args)
        assert not result["may_need_confirmation"]
        assert manager.calls[-1]["payload"] == {
            "media_guid": str(game.guid),
            "replace_media_id": str(video.guid),
            "resolution": "auto",
        }
        device.is_playing = True
        await db_session.commit()
        result = await call(session, "play_game", resolution="2560x1440", **args)
        assert result["may_need_confirmation"]
        assert result["verify_with"] == "my_game_sessions"
        assert manager.calls[-1]["payload"]["resolution"] == "2560x1440"


async def test_game_join_park_and_end_use_only_owner_sessions(
    assistant, test_superuser, db_session, monkeypatch
):
    from unittest.mock import AsyncMock

    from streamarr.infrastructure.messaging import websocket
    from streamarr.modules.gaming.services import session_control, session_updates
    from streamarr.modules.media.models.media import AvailabilityStatus, MediaType

    from .test_devices_api import _create_device, _FakeRemoteControlManager

    manager = _FakeRemoteControlManager()
    monkeypatch.setattr(websocket, "get_websocket_manager", lambda: manager)
    device = await _create_device(db_session, test_superuser, "game-client")
    game = await _create_media_item(
        db_session,
        title="Example game",
        media_type=MediaType.GAMES,
        availability_status=AvailabilityStatus.AVAILABLE,
    )

    async def cards(owner, *, previews):
        assert owner == str(test_superuser.guid) and not previews
        return [
            {
                "session_id": "on-hold",
                "media_id": str(game.guid),
                "devices": 0,
                "context": {"private": "drop", "resolution": "1920x1080"},
            }
        ], []

    monkeypatch.setattr(session_updates, "owned_sessions", cards)
    stop = AsyncMock()
    monkeypatch.setattr(session_control, "stop_game", stop)
    async with assistant(test_superuser, "games") as session:
        tools = {t.name for t in (await session.list_tools()).tools}
        assert "game_media" not in tools
        games = await call(session, "my_game_sessions")
        assert len(games["items"]) == 1 and "context" not in str(games)
        assert games["items"][0]["resolution"] == "1920x1080" and "private" not in str(
            games
        )
        result = await call(
            session,
            "play_game",
            game_guid=str(game.guid),
            device_guid=str(device.guid),
            resolution="2560x1440",
        )
        assert result["resolution"] == "existing"
        assert "resolution" not in manager.calls[-1]["payload"]
        assert manager.calls[-1]["payload"]["session_id"] == "on-hold"
        assert manager.calls[-1]["command"] == "play_game"
        await call(
            session, "park_game", session_id="on-hold", device_guid=str(device.guid)
        )
        assert manager.calls[-1]["command"] == "park_game"
        for args in [
            {"session_id": "on-hold"},
            {"session_id": "other", "confirmed": True},
        ]:
            assert (await session.call_tool("end_game", args)).isError
        stop.assert_not_called()
        await call(session, "end_game", session_id="on-hold", confirmed=True)
        assert stop.await_count == 1 and stop.await_args.kwargs == {"end": True}
    async with assistant(test_superuser, "games", "control") as session:
        await call(
            session,
            "game_media",
            device_guid=str(device.guid),
            session_id="on-hold",
            action="pause",
        )
        assert manager.calls[-1]["command"] == "game_media"
        assert manager.calls[-1]["payload"]["action"] == "pause"


async def test_favorite_and_personal_progress(assistant, test_user, db_session):
    library = await _create_library(db_session)
    item = await _create_media_item(db_session, library_guid=library.guid)
    guid = str(item.guid)
    async with assistant(test_user, "activity", "organize") as session:
        await call(session, "set_media_state", guid=guid, favorite=True, played=True)
        assert (await call(session, "media_state", guid=guid))["is_favorite"]
        assert (await call(session, "my_favorites"))["items"][0]["guid"] == guid
        entry = (await call(session, "viewing_history_page"))["items"][0]
        history_guid = entry["history_guid"]
        assert (
            await session.call_tool(
                "remove_history_entry", {"history_guid": history_guid}
            )
        ).isError
        await call(
            session, "remove_history_entry", history_guid=history_guid, confirmed=True
        )
        assert (await call(session, "viewing_history_page"))["total"] == 0


async def test_playlist_stays_local(
    assistant, test_user, db_session, monkeypatch, tmp_path
):
    from streamarr.infrastructure.messaging import websocket
    from streamarr.modules.media.models.media import MediaFile, MediaType

    from .test_devices_api import _create_device, _FakeRemoteControlManager

    manager = _FakeRemoteControlManager()
    monkeypatch.setattr(websocket, "get_websocket_manager", lambda: manager)
    device = await _create_device(db_session, test_user)
    album = await _create_media_item(
        db_session, title="Collection", media_type=MediaType.ALBUMS
    )
    tracks = [
        await _create_media_item(
            db_session,
            title=str(n),
            parent_guid=album.guid,
            media_type=MediaType.SONGS,
            sequence_number=n,
        )
        for n in (1, 2, 3)
    ]
    for track in (tracks[0], tracks[2]):
        path = tmp_path / (track.title + ".flac")
        path.write_bytes(b"fixture")
        db_session.add(MediaFile(media_item_guid=track.guid, file_path=str(path)))
    await db_session.commit()
    async with assistant(test_user, "control") as session:
        sent = await call(
            session,
            "play_on_device",
            device_guid=str(device.guid),
            guid=str(album.guid),
            mode="play_next",
        )
        assert sent["queued"] == 2 and sent["skipped_missing"] == 1
        assert manager.calls[-1]["payload"]["item_ids"] == [
            str(tracks[i].guid) for i in (0, 2)
        ]
        assert manager.calls[-1]["payload"]["media_type"] == "audio"
