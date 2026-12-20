"""Music detail subscriptions should see committed additions without polling."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, call
from uuid import uuid4

import pytest

from streamarr.integrations.spotify import music_import as music


@pytest.mark.asyncio
async def test_album_and_tracks_signal_only_their_own_parent(monkeypatch):
    service = music.SpotifyMusicImportService(AsyncMock())
    artist = SimpleNamespace(guid=uuid4())
    album = SimpleNamespace(guid=uuid4(), title="Album")
    service.media_service = AsyncMock()
    service.media_service.get_by_external_id.return_value = None
    service.media_service.create_media_item.return_value = album
    service._ensure_music_library = AsyncMock(return_value=True)
    service._create_or_get_artist = AsyncMock(return_value=(artist, []))
    client = AsyncMock()
    client.get_album_details.return_value = {"artists": [{"id": "artist"}], "name": album.title}
    client.get_album_tracks.return_value = [{"id": "one"}, {"id": "two"}]
    service._get_spotify_client = AsyncMock(return_value=client)
    events = AsyncMock()
    monkeypatch.setattr(music, "get_redis_event_service", lambda: events)

    async def add_track(track, parent):
        assert track["id"] in {"one", "two"}
        assert parent == album.guid
        events.publish_media_item_updated.assert_awaited_once_with(artist.guid, "children_updated", {})

    service._import_track = AsyncMock(side_effect=add_track)
    await service.import_album("album")
    assert service._import_track.await_count == 2
    assert events.publish_media_item_updated.await_args_list == [
        call(artist.guid, "children_updated", {}),
        call(album.guid, "children_updated", {}),
    ]


@pytest.mark.asyncio
async def test_event_failure_does_not_fail_committed_import(monkeypatch):
    events = AsyncMock()
    events.publish_media_item_updated.side_effect = ConnectionError("offline")
    monkeypatch.setattr(music, "get_redis_event_service", lambda: events)
    await music._children_changed(uuid4())
    events.publish_media_item_updated.assert_awaited_once()
