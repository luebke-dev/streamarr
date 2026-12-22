"""Tests for playlist wrapper endpoints (/api/playlists/*)."""

import uuid
from datetime import UTC, datetime

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.media.models.media import (
    AvailabilityStatus,
    MediaItem,
    MediaType,
)
from streamarr.modules.users.models.user import User


def test_album_expansion_preserves_selected_song_within_device_limit():
    from streamarr.modules.collections.services.playlists import (
        PlaylistPlayOnDeviceRequest,
        PlaylistQueueItem,
        PlaylistQueueResponse,
    )
    from streamarr.modules.devices.schemas.device import MAX_PLAY_QUEUE_ITEMS

    album = uuid.uuid4()
    items = [
        PlaylistQueueItem(
            playlist_item_id=album,
            media_item_guid=uuid.uuid4(),
            item_type="music",
            queue_index=i,
            title="A" * 250,
        )
        for i in range(MAX_PLAY_QUEUE_ITEMS * 2 + 5)
    ]
    for selected in (0, 3, MAX_PLAY_QUEUE_ITEMS, len(items) - 2):
        queue = PlaylistQueueResponse(
            playlist_id=uuid.uuid4(),
            playlist_name="Anthology",
            start_index=selected,
            items=items,
            total=len(items),
        )
        sent = queue.for_device(
            PlaylistPlayOnDeviceRequest(device_id="desktop", start_position_seconds=40)
        )
        assert len(sent.items) == MAX_PLAY_QUEUE_ITEMS
        assert (
            sent.items[sent.start_index].media_guid == items[selected].media_item_guid
        )
        assert (
            sent.items[sent.start_index + 1].media_guid
            == items[selected + 1].media_item_guid
        )
        assert len(sent.items[0].media_title) == 200
        assert sent.start_position_seconds == 40


class _FakeRemoteControlManager:
    def __init__(self):
        self.calls = []

    async def send_remote_control_command(self, **kwargs):
        self.calls.append(kwargs)
        return {
            "target_device_id": kwargs["target_device_id"],
            "command": kwargs["command"],
            "status": "sent",
            "timestamp": "2026-05-11T00:00:00+00:00",
        }


async def _create_media_item(db: AsyncSession, **overrides) -> MediaItem:
    now = datetime.now(UTC)
    defaults = {
        "guid": uuid.uuid4(),
        "title": "Playlist Movie",
        "media_type": MediaType.MOVIES,
        "parent_guid": None,
        "availability_status": AvailabilityStatus.UNKNOWN,
        "created_at": now,
        "updated_at": now,
    }
    defaults.update(overrides)
    item = MediaItem(**defaults)
    db.add(item)
    await db.commit()
    await db.refresh(item)
    return item


class TestPlaylists:
    async def test_create_playlist(
        self,
        client: AsyncClient,
        test_user: User,
        user_headers,
    ):
        resp = await client.post(
            "/api/playlists",
            headers=user_headers,
            json={"name": "Friday Queue", "visibility": "public", "tags": "movies"},
        )

        assert resp.status_code == 200
        data = resp.json()
        assert data["name"] == "Friday Queue"
        assert data["list_type"] == "USER"
        assert data["tags"] == "movies"

    async def test_list_playlists_excludes_plain_lists(
        self,
        client: AsyncClient,
        test_user: User,
        user_headers,
    ):
        await client.post(
            "/api/lists",
            headers=user_headers,
            json={
                "name": "Plain List",
                "list_type": "user",
                "visibility": "public",
            },
        )
        await client.post(
            "/api/playlists",
            headers=user_headers,
            json={"name": "Movie Playlist", "visibility": "public"},
        )

        resp = await client.get("/api/playlists", headers=user_headers)

        assert resp.status_code == 200
        titles = [item["name"] for item in resp.json()["items"]]
        assert "Movie Playlist" in titles
        assert "Plain List" not in titles

    async def test_add_and_reorder_playlist_items(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        test_user: User,
        user_headers,
    ):
        first = await _create_media_item(db_session, title="First Movie")
        second = await _create_media_item(db_session, title="Second Movie")
        create_resp = await client.post(
            "/api/playlists",
            headers=user_headers,
            json={"name": "Ordered", "visibility": "private"},
        )
        playlist_id = create_resp.json()["guid"]

        first_resp = await client.post(
            f"/api/playlists/{playlist_id}/items",
            headers=user_headers,
            json={"item_type": "movie", "item_guid": str(first.guid)},
        )
        second_resp = await client.post(
            f"/api/playlists/{playlist_id}/items",
            headers=user_headers,
            json={"item_type": "movie", "item_guid": str(second.guid)},
        )
        first_item_id = first_resp.json()["guid"]
        second_item_id = second_resp.json()["guid"]

        reorder_resp = await client.patch(
            f"/api/playlists/{playlist_id}/items/order",
            headers=user_headers,
            json={"item_ids": [second_item_id, first_item_id]},
        )

        assert reorder_resp.status_code == 200
        data = reorder_resp.json()
        assert data["total"] == 2
        assert [item["guid"] for item in data["items"]] == [
            second_item_id,
            first_item_id,
        ]
        assert [item["order_index"] for item in data["items"]] == [0, 1]

    async def test_reorder_rejects_items_from_other_playlist(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        test_user: User,
        user_headers,
    ):
        item = await _create_media_item(db_session)
        first_playlist = await client.post(
            "/api/playlists",
            headers=user_headers,
            json={"name": "First", "visibility": "private"},
        )
        second_playlist = await client.post(
            "/api/playlists",
            headers=user_headers,
            json={"name": "Second", "visibility": "private"},
        )
        add_resp = await client.post(
            f"/api/playlists/{first_playlist.json()['guid']}/items",
            headers=user_headers,
            json={"item_type": "movie", "item_guid": str(item.guid)},
        )

        resp = await client.patch(
            f"/api/playlists/{second_playlist.json()['guid']}/items/order",
            headers=user_headers,
            json={"item_ids": [add_resp.json()["guid"]]},
        )

        assert resp.status_code == 404

    async def test_music_playlist_expands_visible_tracks_without_expanding_public_access(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        user_headers,
        test_user: User,
    ):
        artist = await _create_media_item(
            db_session,
            title="Orchid",
            media_type=MediaType.ARTISTS,
        )
        album = await _create_media_item(
            db_session,
            title="Dawn",
            media_type=MediaType.ALBUMS,
            parent_guid=artist.guid,
        )
        shared = dict(
            parent_guid=album.guid,
            media_type=MediaType.SONGS,
            availability_status=AvailabilityStatus.AVAILABLE,
        )
        await _create_media_item(
            db_session,
            title="Second disc",
            **shared,
            sequence_number=1,
            extra_data={
                "disc_number": 2,
                "album": "Dawn",
                "artist": "Orchid",
                "duration_ms": 94000,
            },
        )
        first = await _create_media_item(
            db_session,
            title="First disc",
            **shared,
            sequence_number=3,
            extra_data={"disc_number": 1},
        )
        missing = await _create_media_item(
            db_session,
            title="Missing song",
            parent_guid=album.guid,
            media_type=MediaType.SONGS,
        )
        await _create_media_item(
            db_session, title="Age restricted", **shared, min_age=18
        )
        test_user.parental_max_age = 12
        await db_session.commit()
        response = await client.post(
            "/api/playlists",
            headers=user_headers,
            json={"name": "Records", "visibility": "public"},
        )
        base = f"/api/playlists/{response.json()['guid']}"
        for media in (artist, album, missing):
            added = await client.post(
                f"{base}/items",
                headers=user_headers,
                json={"item_type": "music", "item_guid": str(media.guid)},
            )
            assert added.status_code in (200, 201), added.text

        result = await client.get(
            f"{base}/queue",
            headers=user_headers,
            params={"start_item_guid": str(album.guid)},
        )
        assert result.status_code == 200, result.text
        queue = result.json()
        titles = ["First disc", "Second disc"] * 2 + ["Missing song"]
        assert [row["title"] for row in queue["items"]] == titles
        assert queue["start_index"] == 2
        assert queue["current_item"]["media_item_guid"] == str(first.guid)
        track = queue["next_item"]
        assert (track["artist"], track["album_title"], track["duration_seconds"]) == (
            "Orchid",
            "Dawn",
            94,
        )
        assert track["parent_guid"] == str(album.guid)
        anonymous = await client.get(f"{base}/queue")
        assert [row["title"] for row in anonymous.json()["items"]] == [
            "Orchid",
            "Dawn",
            "Missing song",
        ]

    async def test_playlist_queue_uses_ordered_items(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        test_user: User,
        user_headers,
    ):
        first = await _create_media_item(db_session, title="First Movie")
        second = await _create_media_item(db_session, title="Second Movie")
        create_resp = await client.post(
            "/api/playlists",
            headers=user_headers,
            json={"name": "Queue", "visibility": "private"},
        )
        playlist_id = create_resp.json()["guid"]

        first_resp = await client.post(
            f"/api/playlists/{playlist_id}/items",
            headers=user_headers,
            json={"item_type": "movie", "item_guid": str(first.guid)},
        )
        second_resp = await client.post(
            f"/api/playlists/{playlist_id}/items",
            headers=user_headers,
            json={"item_type": "movie", "item_guid": str(second.guid)},
        )
        await client.patch(
            f"/api/playlists/{playlist_id}/items/order",
            headers=user_headers,
            json={
                "item_ids": [
                    second_resp.json()["guid"],
                    first_resp.json()["guid"],
                ]
            },
        )

        resp = await client.get(
            f"/api/playlists/{playlist_id}/queue?start_index=1",
            headers=user_headers,
        )

        assert resp.status_code == 200
        data = resp.json()
        assert data["playlist_name"] == "Queue"
        assert data["total"] == 2
        assert [item["title"] for item in data["items"]] == [
            "Second Movie",
            "First Movie",
        ]
        assert data["current_item"]["title"] == "First Movie"
        assert data["previous_item"]["title"] == "Second Movie"
        assert data["next_item"] is None

    async def test_playlist_queue_can_start_by_item_guid(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        test_user: User,
        user_headers,
    ):
        first = await _create_media_item(db_session, title="First Movie")
        second = await _create_media_item(db_session, title="Second Movie")
        create_resp = await client.post(
            "/api/playlists",
            headers=user_headers,
            json={"name": "Queue", "visibility": "private"},
        )
        playlist_id = create_resp.json()["guid"]
        await client.post(
            f"/api/playlists/{playlist_id}/items",
            headers=user_headers,
            json={"item_type": "movie", "item_guid": str(first.guid)},
        )
        await client.post(
            f"/api/playlists/{playlist_id}/items",
            headers=user_headers,
            json={"item_type": "movie", "item_guid": str(second.guid)},
        )

        resp = await client.get(
            f"/api/playlists/{playlist_id}/queue?start_item_guid={second.guid}",
            headers=user_headers,
        )

        assert resp.status_code == 200
        assert resp.json()["current_item"]["media_item_guid"] == str(second.guid)

    async def test_play_playlist_on_device_sends_ordered_queue(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        test_user: User,
        user_headers,
        monkeypatch,
    ):
        from streamarr.infrastructure.messaging import websocket
        from streamarr.runtime.models import Device

        device = Device(
            guid=uuid.uuid4(),
            user_id=test_user.guid,
            device_id="living-room",
            name="Living Room",
            is_active=True,
            is_trusted=False,
        )
        db_session.add(device)
        await db_session.commit()
        first = await _create_media_item(db_session, title="First Movie")
        second = await _create_media_item(db_session, title="Second Movie")
        create_resp = await client.post(
            "/api/playlists",
            headers=user_headers,
            json={"name": "Queue", "visibility": "private"},
        )
        playlist_id = create_resp.json()["guid"]
        await client.post(
            f"/api/playlists/{playlist_id}/items",
            headers=user_headers,
            json={"item_type": "movie", "item_guid": str(first.guid)},
        )
        await client.post(
            f"/api/playlists/{playlist_id}/items",
            headers=user_headers,
            json={"item_type": "movie", "item_guid": str(second.guid)},
        )
        manager = _FakeRemoteControlManager()
        monkeypatch.setattr(websocket, "get_websocket_manager", lambda: manager)

        resp = await client.post(
            f"/api/playlists/{playlist_id}/play-on-device",
            headers=user_headers,
            json={
                "device_id": "living-room",
                "start_item_guid": str(second.guid),
                "start_position_seconds": 12,
                "from_device_id": "phone",
            },
        )

        assert resp.status_code == 200
        assert resp.json()["command"] == "play_queue"
        assert manager.calls[0]["target_device_id"] == "living-room"
        assert manager.calls[0]["command"] == "play_queue"
        assert manager.calls[0]["from_device_id"] == "phone"
        payload = manager.calls[0]["payload"]
        assert payload["start_index"] == 1
        assert payload["start_position_seconds"] == 12
        assert [item["media_title"] for item in payload["items"]] == [
            "First Movie",
            "Second Movie",
        ]

    async def test_private_playlist_queue_requires_access(
        self,
        client: AsyncClient,
        test_user: User,
        user_headers,
    ):
        create_resp = await client.post(
            "/api/playlists",
            headers=user_headers,
            json={"name": "Private Queue", "visibility": "private"},
        )
        playlist_id = create_resp.json()["guid"]

        resp = await client.get(f"/api/playlists/{playlist_id}/queue")

        assert resp.status_code == 403

    async def test_owner_can_update_playlist_metadata(
        self,
        client: AsyncClient,
        test_user: User,
        user_headers,
    ):
        create_resp = await client.post(
            "/api/playlists",
            headers=user_headers,
            json={"name": "Draft", "visibility": "private", "tags": "old"},
        )
        playlist_id = create_resp.json()["guid"]

        resp = await client.put(
            f"/api/playlists/{playlist_id}",
            headers=user_headers,
            json={
                "name": "Updated",
                "description": "New description",
                "name_translations": {"de-DE": "Meine Auswahl"},
                "description_translations": {"de-DE": "Meine Favoriten"},
                "visibility": "public",
                "tags": "updated,movies",
            },
        )

        assert resp.status_code == 200
        data = resp.json()
        assert data["name"] == "Updated"
        assert data["description"] == "New description"
        assert data["visibility"] == "PUBLIC"
        assert data["tags"] == "updated,movies"
        detail = await client.get(f"/api/playlists/{playlist_id}", headers=user_headers)
        assert detail.status_code == 200
        assert detail.json()["name_translations"] == {"de-DE": "Meine Auswahl"}
        assert detail.json()["description_translations"] == {"de-DE": "Meine Favoriten"}

        # Clearing visible tags in the editor must keep this a playable list.
        cleared = await client.put(
            f"/api/playlists/{playlist_id}", headers=user_headers, json={"tags": None}
        )
        assert cleared.status_code == 200
        assert not cleared.json()["tags"]
        queue = await client.get(
            f"/api/playlists/{playlist_id}/queue", headers=user_headers
        )
        assert queue.status_code == 200

    async def test_admin_can_update_user_playlist(
        self,
        client: AsyncClient,
        test_user: User,
        user_headers,
        admin_headers,
    ):
        create_resp = await client.post(
            "/api/playlists",
            headers=user_headers,
            json={"name": "User Playlist", "visibility": "private"},
        )
        playlist_id = create_resp.json()["guid"]

        resp = await client.put(
            f"/api/playlists/{playlist_id}",
            headers=admin_headers,
            json={"name": "Admin Renamed"},
        )

        assert resp.status_code == 200
        assert resp.json()["name"] == "Admin Renamed"

    async def test_non_owner_cannot_update_playlist(
        self,
        client: AsyncClient,
        user_headers,
        admin_headers,
    ):
        create_resp = await client.post(
            "/api/playlists",
            headers=admin_headers,
            json={"name": "Admin Playlist", "visibility": "public"},
        )
        playlist_id = create_resp.json()["guid"]

        resp = await client.put(
            f"/api/playlists/{playlist_id}",
            headers=user_headers,
            json={"name": "Nope"},
        )

        assert resp.status_code == 403

    async def test_owner_can_enable_and_disable_playlist_sharing(
        self,
        client: AsyncClient,
        test_user: User,
        user_headers,
    ):
        create_resp = await client.post(
            "/api/playlists",
            headers=user_headers,
            json={"name": "Share Me", "visibility": "private"},
        )
        playlist_id = create_resp.json()["guid"]

        shared = await client.put(
            f"/api/playlists/{playlist_id}/share",
            headers=user_headers,
            json={"enabled": True},
        )

        assert shared.status_code == 200
        shared_data = shared.json()
        assert shared_data["is_shared"] is True
        assert shared_data["visibility"] == "PUBLIC"
        assert shared_data["share_url"].endswith(f"/playlists/{playlist_id}")

        public_get = await client.get(f"/api/playlists/{playlist_id}")
        assert public_get.status_code == 200

        unshared = await client.put(
            f"/api/playlists/{playlist_id}/share",
            headers=user_headers,
            json={"enabled": False},
        )

        assert unshared.status_code == 200
        assert unshared.json()["is_shared"] is False
        assert unshared.json()["share_url"] is None

        private_get = await client.get(f"/api/playlists/{playlist_id}")
        assert private_get.status_code == 403

    async def test_non_owner_cannot_change_playlist_sharing(
        self,
        client: AsyncClient,
        user_headers,
        admin_headers,
    ):
        create_resp = await client.post(
            "/api/playlists",
            headers=admin_headers,
            json={"name": "Admin Share", "visibility": "public"},
        )
        playlist_id = create_resp.json()["guid"]

        resp = await client.put(
            f"/api/playlists/{playlist_id}/share",
            headers=user_headers,
            json={"enabled": False},
        )

        assert resp.status_code == 403

    async def test_playlist_queue_rejects_out_of_range_start(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        test_user: User,
        user_headers,
    ):
        item = await _create_media_item(db_session)
        create_resp = await client.post(
            "/api/playlists",
            headers=user_headers,
            json={"name": "Queue", "visibility": "private"},
        )
        playlist_id = create_resp.json()["guid"]
        await client.post(
            f"/api/playlists/{playlist_id}/items",
            headers=user_headers,
            json={"item_type": "movie", "item_guid": str(item.guid)},
        )

        resp = await client.get(
            f"/api/playlists/{playlist_id}/queue?start_index=10",
            headers=user_headers,
        )

        assert resp.status_code == 400

    async def test_non_owner_cannot_modify_playlist(
        self,
        client: AsyncClient,
        test_user: User,
        test_superuser: User,
        user_headers,
        admin_headers,
    ):
        create_resp = await client.post(
            "/api/playlists",
            headers=admin_headers,
            json={"name": "Admin Playlist", "visibility": "public"},
        )
        playlist_id = create_resp.json()["guid"]

        resp = await client.post(
            f"/api/playlists/{playlist_id}/items",
            headers=user_headers,
            json={"item_type": "movie", "item_guid": str(uuid.uuid4())},
        )

        assert resp.status_code == 403
