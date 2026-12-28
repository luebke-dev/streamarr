import uuid

from streamarr.modules.downloads.models.downloader import Downloader
from streamarr.modules.downloads.models.downloads import Download
from streamarr.modules.downloads.services.download_control import DownloadControlService
from streamarr.modules.media.models.media import MediaFile, MediaItem, MediaType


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
        guid=uuid.uuid4(),
        label="Test",
        type="usenet_downloader",
        host="http://localhost",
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
    from streamarr.modules.downloads.services.download import DownloadService
    from streamarr.modules.media.models.media import MediaRelease, MediaReleaseLink

    artist = MediaItem(title="Artist", media_type=MediaType.ARTISTS)
    album = MediaItem(title="Album", media_type=MediaType.ALBUMS, parent=artist)
    song = MediaItem(
        title="Song", media_type=MediaType.SONGS, parent=album, sequence_number=2
    )
    release = MediaRelease(
        media_item=song, release_metadata={"match_type": "artist_song"}
    )
    link = MediaReleaseLink(release=release, link_type="nzb")
    download = Download(title="raw", type="SONGS", media_release_link=link)
    meta = DownloadService._build_display_title(download)
    assert meta["display_title"] == "Artist - Song"
    assert meta["episode_number"] is None
    assert meta["show_title"] is None

    release.release_metadata = {"match_type": "artist_album"}
    assert (
        DownloadService._build_display_title(download)["display_title"]
        == "Artist - Album"
    )


async def test_catalog_distinct_file_owners(client, admin_headers, db_session):
    def item(kind, parent=None):
        row = MediaItem(
            guid=uuid.uuid4(), title=kind.value, media_type=kind, parent=parent
        )
        db_session.add(row)
        return row

    def add_file(row, size):
        db_session.add(
            MediaFile(
                media_item_guid=row.guid,
                file_path=f"/test/{uuid.uuid4()}",
                file_size=size,
            )
        )

    movie = item(MediaType.MOVIES)
    item(MediaType.MOVIES)
    show = item(MediaType.SHOWS)
    season = item(MediaType.SEASONS, show)
    first = item(MediaType.EPISODES, season)
    second = item(MediaType.EPISODES, show)
    legacy = item(MediaType.SHOWS, item(MediaType.SHOWS, item(MediaType.SHOWS)))
    item(MediaType.SHOWS)
    book = item(MediaType.BOOKS)
    chapter = item(MediaType.AUDIOBOOK_CHAPTERS, book)
    photo = item(MediaType.PHOTOS)
    video = item(MediaType.HOME_VIDEOS)
    item(MediaType.GAMES)
    await db_session.flush()
    for row, size in [
        (movie, 10),
        (movie, 20),
        (first, 1),
        (second, 2),
        (legacy, 4),
        (chapter, 8),
        (photo, None),
        (video, 16),
    ]:
        add_file(row, size)
    await db_session.commit()
    response = await client.get("/api/settings/dashboard", headers=admin_headers)
    assert response.status_code == 200
    data = response.json()
    for kind, count, present, size in [
        ("MOVIES", 2, 1, 30),
        ("SHOWS", 3, 2, 7),
        ("BOOKS", 1, 1, 8),
        ("GAMES", 1, 0, 0),
    ]:
        assert data["catalog"][kind] == count
        assert data["catalog_with_files"][kind] == present
        assert data["catalog_bytes"].get(kind, 0) == size
    for key in ("catalog", "catalog_with_files", "catalog_bytes", "indexed_bytes"):
        assert not {"PHOTOS", "HOME_VIDEOS"}.intersection(data[key])
    assert sum(data["catalog_bytes"].values()) == sum(data["indexed_bytes"].values())


async def test_game_counts_separate_launcher_and_rom_titles(
    client, admin_headers, db_session
):
    from streamarr.modules.gaming.models.container_profile import ContainerProfile
    from streamarr.modules.media.models.media import AvailabilityStatus

    profile = ContainerProfile(
        guid=uuid.uuid4(), name="launcher", kind="custom", docker_image="test"
    )
    db_session.add(profile)

    def game(ref, *paths, status=AvailabilityStatus.AVAILABLE):
        guid = uuid.uuid4()
        db_session.add(
            MediaItem(
                guid=guid,
                title=str(guid),
                media_type=MediaType.GAMES,
                availability_status=status,
                extra_data={"coordinator": {"profile": ref}},
            )
        )
        for path in paths:
            db_session.add(MediaFile(media_item_guid=guid, file_path=path))

    game("retro", "/roms/test.nes", "/roms/test-alt.nes")
    game("retro", "/PC/game/FG-01.BIN")
    game("retro", "/pc/game/index.bin")
    game("launcher")
    game(str(profile.guid), "/PC/game/main.exe")
    game("launcher", status=AvailabilityStatus.UNKNOWN)
    game("missing")
    game("retro")
    await db_session.commit()
    data = (await client.get("/api/settings/dashboard", headers=admin_headers)).json()
    assert data["available_games"] == {"pc": 2, "retro": 1, "other": 0}
    assert data["catalog"]["GAMES"] == 6
    assert data["catalog_with_files"]["GAMES"] == 2
