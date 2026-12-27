"""Connected apps use the same local-only media routes, with narrow account rights."""

import base64
from datetime import UTC, datetime
from io import BytesIO
from unittest.mock import AsyncMock

import pytest
from PIL import Image

from streamarr.infrastructure.messaging import websocket
from streamarr.modules.integrations.services import devices
from streamarr.modules.media.models.media import AvailabilityStatus, MediaType
from streamarr.shared.remote_control import MusicQueueSnapshot

from .test_devices_api import _create_device, _FakeRemoteControlManager
from .test_integrations import https as https
from .test_integrations import key
from .test_media_api import _create_media_item


@pytest.fixture
async def player(test_superuser, db_session, monkeypatch):
    device = await _create_device(db_session, test_superuser, "music-player")
    manager = _FakeRemoteControlManager(
        active_sessions=[
            {"user_id": str(test_superuser.guid), "device_id": device.device_id}
        ]
    )
    monkeypatch.setattr(websocket, "get_websocket_manager", lambda: manager)
    artist = await _create_media_item(
        db_session, title="Artist", media_type=MediaType.ARTISTS
    )
    album = await _create_media_item(
        db_session, title="Album", media_type=MediaType.ALBUMS, parent_guid=artist.guid
    )
    songs = [
        await _create_media_item(
            db_session,
            title=f"Song {i}",
            media_type=MediaType.SONGS,
            sequence_number=i,
            parent_guid=album.guid,
            availability_status=AvailabilityStatus.AVAILABLE,
        )
        for i in range(1, 5)
    ]
    first = songs[0]
    queue = MusicQueueSnapshot(
        ids=[song.guid for song in songs[:3]],
        index=0,
        repeat="one",
        order=[2, 0, 1],
    )
    device.current_media_guid = first.guid
    device.current_media_type = "audio"
    device.current_media_title = "Do not forward a raw client title"
    device.current_playback_position = 74
    device.current_playback_duration = 222
    device.playback_updated_at = datetime.now(UTC)
    device.is_playing = True
    device.device_info = {
        "capabilities": {
            "supported_commands": ["play_command", "volume", "playback_options"],
            "supports_play_queue": True,
            "supports_volume_control": True,
            "supports_remote_play_media": True,
        },
        "playback_volume": 0.0,
        "queue_state": queue.device_state(str(first.guid)),
        "unrelated": "do not forward",
    }
    await db_session.commit()
    return device, manager, artist, album, songs


@pytest.mark.parametrize("copied_path", [False, True])
async def test_connected_music_and_uploaded_artwork(
    client, admin_headers, player, tmp_path, monkeypatch, db_session, copied_path
):
    device, manager, artist, album, songs = player
    monkeypatch.setenv("STREAMARR_ARTWORK_DIR", str(tmp_path / "posters"))
    contents = BytesIO()
    Image.new("RGB", (20, 10), (40, 50, 60)).save(contents, format="PNG")
    upload = await client.post(
        f"/api/media/{album.guid}/images/poster/upload",
        headers=admin_headers,
        json={
            "file_name": "cover.png",
            "content_type": "image/png",
            "content_base64": base64.b64encode(contents.getvalue()).decode("ascii"),
        },
    )
    assert upload.status_code == 200
    if copied_path:
        # A local music import copies the album cover URL to its tracks.
        songs[0].poster_path = upload.json()["stored_path"]
        await db_session.commit()
    reader = await key(client, admin_headers)
    response = await client.get("/api/devices/me", headers=reader)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "private, no-store"
    row = response.json()["items"][0]
    assert row["guid"] == str(device.guid)
    assert row["current_media_title"] == songs[0].title
    assert row["current_playback_position"] == 74
    assert row["media_details"]["artwork_guid"] == str(album.guid)
    assert row["media_details"]["artist"] == artist.title
    assert row["media_details"]["album"] == album.title
    assert row["media_details"]["track"] == 1
    assert row["device_info"]["playback_volume"] == 0
    assert row["device_info"]["queue_state"] == {
        "count": 3,
        "current_index": 0,
        "play_order_index": 1,
        "repeat_mode": "one",
        "shuffle": True,
    }
    assert str(songs[1].guid) not in response.text
    for private in [
        "unrelated",
        "device_id",
        "client title",
        "last_ip_address",
        upload.json()["stored_path"],
    ]:
        assert private not in response.text
    path = f"/api/media/{songs[0].guid}/images/poster/proxy"
    assert (await client.get(path, headers=reader)).status_code == 404
    cover = await client.get(
        path,
        headers=reader,
        params={"fallback": "true", "max_width": 10, "max_height": 10, "format": "jpg"},
    )
    assert cover.status_code == 200
    assert cover.headers["content-type"] == "image/jpeg"
    assert cover.headers["vary"].lower().startswith("authorization")
    assert Image.open(BytesIO(cover.content)).size == (10, 5)
    assert (
        await client.get(path, headers=reader, params={"max_width": 2048})
    ).status_code == 422
    assert (await client.get(path)).status_code == 401
    assert not manager.calls


async def test_song_artwork_cannot_redirect_to_unrelated_item(
    client, db_session, admin_headers, player, monkeypatch
):
    from streamarr.modules.artwork.services import artwork_storage

    _, _, _, _, songs = player
    other = songs[-1].guid
    songs[0].poster_path = artwork_storage.asset_url(
        other, "poster", f"{other}-poster-{'a' * 32}.jpg"
    )
    await db_session.commit()
    reader = await key(client, admin_headers)
    row = (await client.get("/api/devices/me", headers=reader)).json()["items"][0]
    assert "artwork_guid" not in row["media_details"]
    monkeypatch.setattr(
        artwork_storage, "read_asset", lambda *_: pytest.fail("unrelated asset")
    )
    cover = await client.get(
        f"/api/media/{songs[0].guid}/images/poster/proxy?fallback=true", headers=reader
    )
    assert cover.status_code == 404


async def test_transfer_active_audiobook(
    client, db_session, test_superuser, admin_headers, player
):
    source, manager, *_ = player
    book = await _create_media_item(
        db_session, title="Story", media_type=MediaType.BOOKS
    )
    target = await _create_device(db_session, test_superuser, "target")
    from streamarr.modules.devices.services.sessions import now_playing_for_device
    from streamarr.modules.notifications.routes.ws import _update_client_info

    source.current_media_type = "audiobook"
    source.current_media_guid = book.guid
    chapter = "7e345eee-09cb-42dd-901a-7f113e6f67d0"
    _update_client_info(source, {"media_source_id": chapter})
    assert str(now_playing_for_device(source).media_source_id) == chapter
    await db_session.commit()
    reader = await key(client, admin_headers)
    control = await key(client, admin_headers, "control")
    path = f"/api/devices/{target.guid}/commands"
    transfer = {
        "command": "receive_playback",
        "payload": {
            "source_device_guid": str(source.guid),
            "media_guid": str(book.guid),
        },
    }
    assert (await client.post(path, headers=reader, json=transfer)).status_code == 403
    assert (await client.post(path, headers=control, json=transfer)).status_code == 200
    assert manager.calls[-1]["command"] == "receive_playback"
    assert manager.calls[-1]["payload"] == {
        "source_device_id": source.device_id,
        "media_guid": str(book.guid),
    }
    source.is_playing = False
    _update_client_info(source, {})
    assert now_playing_for_device(source).media_source_id is None
    await db_session.commit()
    assert (await client.post(path, headers=control, json=transfer)).status_code == 400
    assert len(manager.calls) == 1


async def test_music_queue_and_control_modes(
    client, admin_headers, player, monkeypatch
):
    device, manager, _, _, songs = player
    control = await key(client, admin_headers, "control")
    path = f"/api/devices/{device.guid}/commands"
    local = AsyncMock(return_value={x.guid for x in songs})
    monkeypatch.setattr(devices, "available_local_items", local)
    for payload in [{"shuffle": True}, {"repeat": "all"}, {"repeat": "off"}]:
        resp = await client.post(
            path,
            headers=control,
            json={"command": "playback_options", "payload": payload},
        )
        assert resp.status_code == 200 and resp.json()["status"] == "sent"
        assert manager.calls[-1]["payload"] == payload
    selected = [str(songs[-1].guid)]
    for mode in ["play_now", "play_next", "play_last"]:
        payload = {"item_ids": selected, "play_command": mode}
        resp = await client.post(
            path, headers=control, json={"command": "play_command", "payload": payload}
        )
        assert resp.status_code == 200
        assert manager.calls[-1]["payload"]["play_command"] == mode
        assert manager.calls[-1]["payload"]["item_ids"] == selected
    resp = await client.post(
        path,
        headers=control,
        json={
            "command": "play_command",
            "payload": {
                "item_ids": selected,
                "play_command": "play_now",
                "keep_queue": True,
            },
        },
    )
    assert resp.status_code == 200
    sent = manager.calls[-1]["payload"]
    assert sent["item_ids"] == [str(songs[i].guid) for i in (0, 3, 1, 2)]
    assert sent["start_index"] == 1
    assert sent["music"] == {"order": [3, 0, 1, 2], "repeat": "one"}
    local.return_value = set()
    failed = await client.post(
        path,
        headers=control,
        json={"command": "play_command", "payload": {"item_ids": selected}},
    )
    assert failed.status_code == 400
    assert len(manager.calls) == 7


async def test_scoped_catalog_browse_and_no_second_api(client, admin_headers, player):
    _, _, _, album, songs = player
    reader = await key(client, admin_headers)
    data = await client.get(
        "/api/media",
        params={
            "parent_guid": str(album.guid),
            "include_children": "true",
            "order_by": "sequence_number",
            "order_desc": "false",
        },
        headers=reader,
    )
    assert data.status_code == 200
    assert [row["guid"] for row in data.json()["items"]] == [
        str(song.guid) for song in songs
    ]
    for path in [
        "/api/favorites",
        "/api/lists?owner=me",
        "/api/viewing-history/continue-watching",
    ]:
        assert (await client.get(path, headers=reader)).status_code == 200
    for path in [
        "/api/integrations/devices",
        "/api/integrations/playbacks",
        "/api/integrations/catalog",
        "/api/integrations/game-sessions",
    ]:
        assert (await client.get(path, headers=reader)).status_code == 404


async def test_queue_is_per_device_and_slot_is_verified(
    client, admin_headers, test_superuser, test_user, db_session, player, tmp_path
):
    from streamarr.modules.media.models.media import MediaFile

    device, manager, _, _, songs = player
    other = await _create_device(db_session, test_superuser, "other")
    outsider = await _create_device(db_session, test_user, "another-account")
    first = songs[0].guid
    for target in [other, outsider]:
        target.current_media_guid = first
        target.current_media_type = "audio"
        target.device_info = {
            "queue_state": MusicQueueSnapshot(
                ids=[first, first], index=0, repeat="off"
            ).device_state(str(first))
        }
    for song in songs:
        file = tmp_path / f"{song.guid}.flac"
        file.write_bytes(b"fixture")
        db_session.add(MediaFile(file_path=str(file), media_item_guid=song.guid))
    await db_session.commit()
    control = await key(client, admin_headers, "control")
    path = f"/api/music/queue/{first}"
    response = await client.get(
        path, headers=control, params={"device_guid": str(device.guid)}
    )
    assert response.status_code == 200
    assert response.json()["order"] == [2, 0, 1]
    assert [row["guid"] for row in response.json()["tracks"]] == [
        str(s.guid) for s in songs[:3]
    ]
    assert "poster_path" not in response.text and "extra_data" not in response.text
    data = await client.get(
        path, headers=control, params={"device_guid": str(other.guid)}
    )
    assert [row["guid"] for row in data.json()["tracks"]] == [str(first), str(first)]
    assert (
        await client.get(
            path, headers=control, params={"device_guid": str(outsider.guid)}
        )
    ).json() is None
    target = f"/api/devices/{device.guid}/commands"
    body = {
        "item_ids": [str(songs[2].guid)],
        "play_command": "play_now",
        "start_index": 2,
        "keep_queue": True,
    }
    result = await client.post(
        target, headers=control, json={"command": "play_command", "payload": body}
    )
    assert result.status_code == 200
    sent = manager.calls[-1]["payload"]
    assert sent["item_ids"] == [str(song.guid) for song in songs[:3]]
    assert sent["start_index"] == 2
    assert sent["music"] == {"order": [2, 0, 1], "repeat": "one"}
    for invalid in [
        {"start_index": 0},
        {"keep_queue": False},
        {"play_command": "play_next"},
    ]:
        response = await client.post(
            target,
            headers=control,
            json={"command": "play_command", "payload": body | invalid},
        )
        assert response.status_code == 400
    assert len(manager.calls) == 1


@pytest.mark.parametrize(
    ("kind", "image_type", "width"),
    [
        (MediaType.EPISODES, "poster", "w300"),
        (MediaType.MOVIES, "poster", "w500"),
        (MediaType.SHOWS, "backdrop", "w1280"),
    ],
)
async def test_relative_artwork_matches_client_sizes(
    client, db_session, admin_headers, monkeypatch, kind, image_type, width
):
    from streamarr.modules.media.routes import images

    item = await _create_media_item(
        db_session, media_type=kind, **{f"{image_type}_path": "/Example-id5.jpg"}
    )
    reader = await key(client, admin_headers)
    contents = BytesIO()
    Image.new("RGB", (10, 10), (50, 100, 200)).save(contents, format="JPEG")
    fetch = AsyncMock(return_value=(contents.getvalue(), "image/jpeg"))
    monkeypatch.setattr(images.image_cache, "fetch_remote_image", fetch)
    monkeypatch.setattr(images, "check_and_record", AsyncMock(return_value=True))
    monkeypatch.setattr(images, "_artwork_cache_enabled", lambda: False)
    response = await client.get(
        f"/api/media/{item.guid}/images/{image_type}/proxy",
        params={
            "max_width": 640,
            "max_height": 640,
            "format": "jpg",
            "fallback": "true",
        },
        headers=reader,
    )
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/jpeg"
    assert response.headers["cache-control"].startswith("private")
    fetch.assert_awaited_once_with(
        f"https://image.tmdb.org/t/p/{width}/Example-id5.jpg"
    )


@pytest.mark.parametrize(
    "value",
    [
        "/images/foo.jpg",
        "/api/media/photo.jpg",
        "//example.org/p.png",
        "/folder/private.png",
        "/abc.jpg?x=y",
        None,
    ],
)
def test_local_paths_stay_local(value):
    from streamarr.modules.artwork.services.image_cache import provider_artwork_url

    assert provider_artwork_url(value, "w500") is None
