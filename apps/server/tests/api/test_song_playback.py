"""One user-initiated song request, from an isolated feed to the audio endpoint."""

from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest

from streamarr.modules.acquisition import tasks
from streamarr.modules.acquisition.services.auto_download import AutoDownloadService
from streamarr.modules.acquisition.services.release_search import ReleaseSearchService
from streamarr.modules.downloads.models.downloader import Downloader
from streamarr.modules.downloads.services.download import DownloadService
from streamarr.modules.downloads.services.download_status import playback_requested
from streamarr.modules.downloads.services.downloader import DownloaderService
from streamarr.modules.downloads.tasks import add_music_download
from streamarr.modules.media.models.media import (
    MediaItem,
    MediaRelease,
    MediaReleaseLink,
    MediaType,
)
from streamarr.modules.playback.queries import current_download
from streamarr.modules.settings.services.store import SettingsService
from tests.api.test_download_control_api import StubClient
from tests.music.test_album_import import audio, import_files, requires_probe
from tests.music.test_local_collection import collection
from tests.music.test_music_releases import configured_indexer, feed_client

pytestmark = pytest.mark.usefixtures("media_runner")


def album_feed(request):
    assert request.url.params["t"] == "music"
    return httpx.Response(
        200,
        json={
            "channel": {
                "item": {
                    "title": "Two-Tone Choir-Night Music-16BIT-44-KHZ-WEB-FLAC-2024-GROUP",
                    "link": "https://newznab.example/pack.nzb",
                    "size": "29000000",
                }
            }
        },
    )


@requires_probe
@pytest.mark.asyncio
@pytest.mark.usefixtures("token_sessions")
async def test_song_acquisition_pause_and_direct_audio(
    client, db_session, user_headers, tmp_path, monkeypatch
):
    db = db_session
    await collection(db, tmp_path / "music")
    await SettingsService(db).set("automation.import_mode", "register")
    artist = MediaItem(media_type=MediaType.ARTISTS, title="Two-Tone Choir")
    album = MediaItem(media_type=MediaType.ALBUMS, parent=artist, title="Night Music")
    song = MediaItem(
        media_type=MediaType.SONGS, title="Rain", sequence_number=1, parent=album
    )
    downloader = Downloader(
        guid=uuid4(),
        type="usenet_downloader",
        label="Test",
        host="http://usenet.example",
    )
    sibling = MediaItem(
        media_type=MediaType.SONGS, title="Snow", sequence_number=2, parent=album
    )
    db.add_all([song, sibling, downloader, configured_indexer("newznab", 3040)])
    await db.flush()
    legacy = MediaRelease(
        title="Rain", media_item_guid=song.guid, blacklisted_reason="failed"
    )
    legacy.links = [
        MediaReleaseLink(
            link_type="spotify",
            link="spotify:track:example",
            blacklisted_reason="failed",
        )
    ]
    db.add(legacy)
    await db.commit()
    song_id = song.guid
    feed_client(monkeypatch, album_feed)
    monkeypatch.setattr(
        "streamarr.modules.indexers.services.indexer.record_indexer", AsyncMock()
    )
    queue = StubClient(paused=True)
    queue.add_by_url = AsyncMock(return_value={"job_id": str(uuid4())})
    queue.promote_job = AsyncMock(return_value=True)
    monkeypatch.setattr(DownloaderService, "get_client", staticmethod(lambda _: queue))
    for job in (
        tasks.search_media_item_releases,
        tasks.auto_download_media_item,
        add_music_download,
    ):
        monkeypatch.setattr(job, "kiq", AsyncMock())
    monkeypatch.setattr(
        "streamarr.modules.playback.routes.stream._ALLOWED_MEDIA_ROOTS", (tmp_path,)
    )

    async def play(**params):
        result = await client.post(
            f"/api/play/{song_id}", headers=user_headers, params=params
        )
        assert result.status_code == 200
        return result.json()

    async def availability():
        result = await client.get(
            f"/api/media/{song_id}/availability", headers=user_headers
        )
        assert result.status_code == 200
        return result.json()

    for collection_id in (artist.guid, album.guid):
        response = await client.get(
            f"/api/media/{collection_id}/availability", headers=user_headers
        )
        assert response.status_code == 200
        assert response.json()["status"] == "downloadable"
    assert (await play(local_only=True))["status"] == "unavailable"
    tasks.search_media_item_releases.kiq.assert_not_awaited()
    tasks.auto_download_media_item.kiq.assert_not_awaited()
    assert not await playback_requested(song_id)
    assert (await play())["status"] == "searching"
    assert await playback_requested(song_id)
    search = tasks.search_media_item_releases.kiq
    search.assert_awaited_once()
    monkeypatch.setattr(ReleaseSearchService, "_publish_releases_updated", AsyncMock())
    await tasks.search_media_item_releases(
        *search.await_args.args, **search.await_args.kwargs
    )
    assert (await availability())["download_phase"] == "preparing"
    assert (await play())["download_phase"] == "preparing"
    acquire = tasks.auto_download_media_item.kiq
    acquire.assert_awaited_once()
    await db.refresh(song, ["releases"])
    assert acquire.await_args.kwargs["priority"] == 10
    assert await AutoDownloadService(db).auto_download(
        *acquire.await_args.args, **acquire.await_args.kwargs
    )
    job = await current_download(db, song_id)
    assert job.title == album.title and job.type == "ALBUMS"
    other = await client.post(f"/api/play/{sibling.guid}", headers=user_headers)
    assert other.status_code == 200 and other.json()["download_phase"] == "paused"
    wait = await client.get(
        f"/api/media/{sibling.guid}/availability", headers=user_headers
    )
    assert wait.status_code == 200 and wait.json()["download_phase"] == "paused"
    assert (await current_download(db, sibling.guid)).guid == job.guid
    search.assert_awaited_once()
    acquire.assert_awaited_once()
    add_music_download.kiq.assert_awaited_once()
    assert add_music_download.kiq.await_args.args[0] == str(job.media_release_link_guid)
    assert (await availability())["download_phase"] == "paused"
    assert (await play())["download_phase"] == "paused"
    acquire.assert_awaited_once()
    assert not queue.calls
    submitted = await DownloadService(db).add_media_download(
        job.media_release_link_guid, [downloader], "music"
    )
    assert submitted.guid == job.guid
    queue.add_by_url.assert_awaited_once_with(
        "https://newznab.example/pack.nzb", job_id=str(job.guid), priority=10
    )
    assert (await play())["download_phase"] == "paused"
    assert submitted.priority == 10
    queue.promote_job.assert_not_awaited()
    queue.add_by_url.assert_awaited_once()
    assert not queue.calls

    path = audio(
        tmp_path / "pack" / "01.flac", "Rain", 1, artist=artist.title, album=album.title
    )
    assert (await import_files(db, song, [path]))["success"]
    assert (await availability())["status"] == "available"
    assert (await play(local_only=True))["status"] == "ready"
    ready = await play()
    assert ready["status"] == "ready" and ready["audio_only"]
    response = await client.get(
        "/api/stream/audio/file", params={"token": ready["token"]}
    )
    assert response.status_code == 200
    assert (
        response.content.startswith(b"fLaC") and response.content == path.read_bytes()
    )
