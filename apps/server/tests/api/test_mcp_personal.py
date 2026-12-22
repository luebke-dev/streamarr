"""End-to-end personal tools on the real Streamable HTTP transport."""

from contextlib import asynccontextmanager

import pytest
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from streamarr.core.config import settings
from streamarr.modules.mcp.routes.mcp_server import mcp_lifespan
from streamarr.runtime.api import app

from .test_media_api import _create_library, _create_media_item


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
        state = await call(session, "set_media_state", guid=guid, liked=True)
        assert state["is_liked"]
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

    from .test_devices_api import _create_device, _FakeRemoteControlManager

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

    async def cards(owner, _db, previews):
        assert owner == str(test_superuser.guid) and not previews
        return [
            {
                "session_id": "on-hold",
                "media_id": str(game.guid),
                "devices": 0,
                "context": {"private": "drop"},
            }
        ]

    monkeypatch.setattr(session_updates, "session_cards", cards)
    stop = AsyncMock()
    monkeypatch.setattr(session_control, "stop_game", stop)
    async with assistant(test_superuser, "games") as session:
        tools = {t.name for t in (await session.list_tools()).tools}
        assert "game_media" not in tools
        games = await call(session, "my_game_sessions")
        assert len(games["items"]) == 1 and "context" not in str(games)
        await call(
            session, "play_game", game_guid=str(game.guid), device_guid=str(device.guid)
        )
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
