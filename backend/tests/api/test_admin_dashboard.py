import uuid

from streamarr.models.downloader import Downloader
from streamarr.models.downloads import Download
from streamarr.models.media import MediaFile, MediaItem, MediaType
from streamarr.services.download_control import DownloadControlService


async def test_dashboard_superuser_only(client, user_headers):
    response = await client.get("/api/settings/dashboard", headers=user_headers)
    assert response.status_code == 403


async def test_dashboard_counts_children_and_indexed_bytes(
    client, admin_headers, db_session
):
    album = MediaItem(guid=uuid.uuid4(), title="Album", media_type=MediaType.ALBUMS)
    song = MediaItem(
        guid=uuid.uuid4(), title="Track", media_type=MediaType.SONGS, parent=album
    )
    db_session.add_all([album, song])
    await db_session.flush()
    db_session.add(
        MediaFile(
            media_item_guid=song.guid,
            file_path="/offline/a.ogg",
            file_name="a.ogg",
            file_size=4096,
        )
    )
    await db_session.commit()
    response = await client.get("/api/settings/dashboard", headers=admin_headers)
    assert response.status_code == 200
    assert response.json()["catalog"]["SONGS"] == 1
    assert response.json()["indexed_bytes"]["SONGS"] == 4096


async def test_dashboard_queue_and_recent_limit(client, admin_headers, db_session):
    dl = Downloader(
        guid=uuid.uuid4(), label="Test", type="test", host="http://localhost"
    )
    db_session.add(dl)
    await db_session.flush()
    for status in (
        "Downloading",
        "in_progress",
        "Paused",
        "pending",
        "Queued",
        "Imported",
    ):
        db_session.add(
            Download(title="Test", type="SONGS", downloader_id=dl.guid, status=status)
        )
    await db_session.commit()
    assert await DownloadControlService(db_session)._status_counts() == {
        "downloading": 2,
        "queued": 2,
        "paused": 1,
    }
    response = await client.get("/api/downloads?limit=2", headers=admin_headers)
    assert response.status_code == 200
    assert len(response.json()) == 2


def test_recent_tracks_have_artist_and_no_episode_code():
    from types import SimpleNamespace

    from streamarr.services.download import DownloadService

    artist = MediaItem(title="Artist", media_type=MediaType.ARTISTS)
    album = MediaItem(title="Album", media_type=MediaType.ALBUMS, parent=artist)
    song = MediaItem(title="Song", media_type=MediaType.SONGS, parent=album, sequence_number=2)
    link = SimpleNamespace(release=SimpleNamespace(media_item=song))
    download = SimpleNamespace(title="raw", media_release_link=link)
    meta = DownloadService._build_display_title(download)
    assert meta["display_title"] == "Artist - Song"
    assert meta["episode_number"] is None
    assert meta["show_title"] is None
