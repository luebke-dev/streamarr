"""Import placement: register in place or move into the library.

`automation.import_mode` decides what happens to a finished download. The
historical behaviour ("register") suits rclone-backed instances where the
download folder *is* the library entry; "library" is Sonarr/Radarr semantics -
move the file into the library under its final name and drop the download copy.
"""

import asyncio
import uuid
from unittest.mock import AsyncMock, Mock, call

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.libraries.services import video_import
from streamarr.modules.libraries.types.base import (
    IMPORT_MODE_LIBRARY,
    IMPORT_MODE_REGISTER,
    get_import_mode,
)
from streamarr.modules.libraries.types.movies import MovieLibraryPlugin
from streamarr.modules.libraries.types.shows import ShowLibraryPlugin
from streamarr.modules.media.models.media import (
    AvailabilityStatus,
    MediaFile,
    MediaItem,
    MediaRelease,
    MediaType,
)
from streamarr.modules.settings.services.store import SettingsService


def _media_file(path) -> MediaFile:
    return MediaFile(
        guid=uuid.uuid4(),
        media_item_guid=uuid.uuid4(),
        file_path=str(path),
        file_name=path.name,
        file_size=123,
    )


class TestGetImportMode:
    async def test_default_is_register(self, db_session: AsyncSession):
        assert await get_import_mode(db_session) == IMPORT_MODE_REGISTER

    async def test_library_mode_is_read_from_settings(self, db_session: AsyncSession):
        await SettingsService(db_session).set("automation.import_mode", "library")
        assert await get_import_mode(db_session) == IMPORT_MODE_LIBRARY

    async def test_unknown_value_falls_back_to_register(self, db_session: AsyncSession):
        """A stray value must never silently turn imports into file moves."""
        await SettingsService(db_session).set("automation.import_mode", "move-please")
        assert await get_import_mode(db_session) == IMPORT_MODE_REGISTER


class TestFinalizeImportLocation:
    async def test_register_mode_leaves_the_file_alone(
        self, db_session: AsyncSession, tmp_path
    ):
        plugin = MovieLibraryPlugin()
        source = tmp_path / "downloads" / "Some.Movie.2024.mkv"
        source.parent.mkdir(parents=True)
        source.write_bytes(b"x")

        called = False

        async def _promote(_media_file, _db):
            nonlocal called
            called = True
            return {"success": True}

        plugin.promote_to_library = _promote
        result = await plugin.finalize_import_location(_media_file(source), db_session)

        assert result == {"success": True, "moved": False}
        assert called is False
        assert source.exists()

    async def test_library_mode_moves_and_drops_the_download_copy(
        self, db_session: AsyncSession, tmp_path
    ):
        await SettingsService(db_session).set("automation.import_mode", "library")
        plugin = ShowLibraryPlugin()
        source = tmp_path / "downloads" / "Show.S01E01.mkv"
        source.parent.mkdir(parents=True)
        source.write_bytes(b"payload")
        destination = (
            tmp_path / "library" / "Show (2020)" / "Season 01" / "Show - S01E01.mkv"
        )
        media_file = _media_file(source)

        async def _promote(mf, _db):
            # Mirrors the real promotion path: copy, then repoint the row.
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(b"payload")
            mf.file_path = str(destination)
            return {"success": True, "file_path": str(destination)}

        plugin.promote_to_library = _promote
        result = await plugin.finalize_import_location(media_file, db_session)

        assert result["success"] is True
        assert result["moved"] is True
        assert result["source_removed"] is True
        assert media_file.file_path == str(destination)
        assert destination.exists()
        assert source.exists() is False

    async def test_failed_promotion_keeps_the_download(
        self, db_session: AsyncSession, tmp_path
    ):
        await SettingsService(db_session).set("automation.import_mode", "library")
        plugin = MovieLibraryPlugin()
        source = tmp_path / "downloads" / "Movie.mkv"
        source.parent.mkdir(parents=True)
        source.write_bytes(b"x")

        async def _promote(_mf, _db):
            return {"success": False, "error": "Source missing"}

        plugin.promote_to_library = _promote
        result = await plugin.finalize_import_location(_media_file(source), db_session)

        assert result["success"] is False
        assert result["moved"] is False
        assert source.exists() is True

    async def test_leftover_download_copy_is_not_an_import_failure(
        self, db_session: AsyncSession, tmp_path, monkeypatch
    ):
        """The library copy is what matters; a stuck unlink is only a warning."""
        await SettingsService(db_session).set("automation.import_mode", "library")
        plugin = MovieLibraryPlugin()
        source = tmp_path / "downloads" / "Movie.mkv"
        source.parent.mkdir(parents=True)
        source.write_bytes(b"x")
        destination = tmp_path / "library" / "Movie (2024)" / "Movie.mkv"
        media_file = _media_file(source)

        async def _promote(_mf, _db):
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(b"x")
            _mf.file_path = str(destination)
            return {"success": True, "file_path": str(destination)}

        plugin.promote_to_library = _promote

        real_to_thread = asyncio.to_thread

        async def _to_thread(func, *args, **kwargs):
            if getattr(func, "__name__", "") == "unlink":
                raise OSError("stale NFS handle")
            return await real_to_thread(func, *args, **kwargs)

        monkeypatch.setattr(
            "streamarr.modules.libraries.types.base.asyncio.to_thread", _to_thread
        )
        result = await plugin.finalize_import_location(media_file, db_session)

        assert result["success"] is True
        assert result["moved"] is True
        assert result["source_removed"] is False
        assert destination.exists() is True
        assert source.exists() is True

    async def test_plugin_without_promotion_path_is_left_in_place(
        self, db_session: AsyncSession, tmp_path
    ):
        await SettingsService(db_session).set("automation.import_mode", "library")

        class _NoPromotionPlugin(MovieLibraryPlugin):
            # Music/games style plugin: no promotion path at all.
            promote_to_library = None

        plugin = _NoPromotionPlugin()
        source = tmp_path / "downloads" / "Movie.mkv"
        source.parent.mkdir(parents=True)
        source.write_bytes(b"x")

        result = await plugin.finalize_import_location(_media_file(source), db_session)

        assert result == {"success": True, "moved": False}
        assert source.exists() is True


@pytest.mark.parametrize("linked", [True, False])
async def test_video_registration_resumes_only_the_same_pending_source(
    db_session, tmp_path, linked
):
    movie = MediaItem(media_type=MediaType.MOVIES, title="Example", guid=uuid.uuid4())
    release = MediaRelease(media_item_guid=movie.guid, title="First")
    other = MediaRelease(media_item_guid=movie.guid, title="Second")
    db_session.add_all([movie, release, other])
    await db_session.commit()

    def candidate(name="source.mkv", size=123, source=release if linked else None):
        file = _media_file(tmp_path / name)
        file.media_item_guid = movie.guid
        file.source_release_guid = source.guid if source else None
        file.file_size = size
        return file

    async def register(file):
        return await video_import._register_video(db_session, file)

    original = await register(candidate())
    assert (await register(candidate())).guid == original.guid
    assert (await register(candidate(source=other))).guid != original.guid
    assert (await register(candidate(size=124))).guid != original.guid
    assert (await register(candidate("another.mkv"))).guid != original.guid
    assert len((await db_session.scalars(select(MediaFile))).all()) == 4


@pytest.mark.parametrize("episode", [False, True])
async def test_video_import_waits_for_metadata_and_publishes_once(
    db_session, tmp_path, monkeypatch, episode
):
    if episode:
        show = MediaItem(media_type=MediaType.SHOWS, title="Example", guid=uuid.uuid4())
        season = MediaItem(
            guid=uuid.uuid4(),
            media_type=MediaType.SEASONS,
            title="One",
            parent_guid=show.guid,
            sequence_number=1,
        )
        item = MediaItem(
            media_type=MediaType.EPISODES,
            title="Two",
            parent_guid=season.guid,
            sequence_number=2,
        )
        db_session.add_all([show, season])
        plugin = ShowLibraryPlugin()
        labels = {"show_title": "Example", "season_number": 1, "episode_number": 2}
    else:
        item = MediaItem(media_type=MediaType.MOVIES, title="Example")
        plugin = MovieLibraryPlugin()
        labels = {"movie_title": "Example"}
    db_session.add(item)
    await db_session.commit()
    path = tmp_path / "example.mkv"
    path.write_bytes(b"fixture")
    probe = {
        "format": {"duration": "99.5", "bit_rate": "2200000"},
        "video_streams": [{"width": 1920, "height": 800, "codec_name": "h264"}],
    }
    probe_call = AsyncMock(side_effect=[{}, {"format": {}}, probe])
    place = AsyncMock()
    link = AsyncMock()
    publish = AsyncMock()
    fingerprint = AsyncMock(return_value=True)
    sleep = AsyncMock()
    monkeypatch.setattr(plugin, "probe_media_file", probe_call)
    monkeypatch.setattr(plugin, "finalize_import_location", place)
    monkeypatch.setattr(
        video_import, "asyncio", Mock(sleep=sleep, to_thread=asyncio.to_thread)
    )
    monkeypatch.setattr(
        video_import.upgrade_interfaces, "link_media_file_to_release", link
    )
    monkeypatch.setattr(
        video_import.ChromaprintService, "extract_and_store_fingerprint", fingerprint
    )
    monkeypatch.setattr(
        video_import.redis_event,
        "get_redis_event_service",
        lambda: Mock(publish_media_item_updated=publish),
    )
    release = object()
    result = await plugin.handle_completed_download(
        download_context={"media_item": item, "release": release, "manual": episode},
        files=[path],
        db=db_session,
    )
    assert result == {"success": True, "files_imported": 1, **labels}
    assert sleep.await_args_list == [call(1), call(2)]
    assert item.availability_status == AvailabilityStatus.AVAILABLE
    file = (await db_session.scalars(select(MediaFile))).one()
    assert file.media_item_guid == item.guid
    assert (file.duration, file.quality, file.bitrate) == (99.5, "1080p", 2200)
    assert (file.file_size, file.file_name, file.format) == (7, "example.mkv", "mkv")
    link.assert_awaited_once_with(db_session, file, release, item.media_type)
    publish.assert_awaited_once_with(
        media_item_id=item.guid,
        update_type="media_available",
        data={"files_imported": 1},
    )
    if episode:
        place.assert_not_awaited()
        fingerprint.assert_awaited_once_with(file.guid)
    else:
        place.assert_awaited_once_with(file, db_session)
        fingerprint.assert_not_awaited()


async def test_unprobed_video_stays_unavailable_after_last_retry(
    db_session, tmp_path, monkeypatch
):
    item = MediaItem(media_type=MediaType.MOVIES, title="Unprobed")
    db_session.add(item)
    await db_session.commit()
    plugin = MovieLibraryPlugin()
    sleep = AsyncMock()
    monkeypatch.setattr(plugin, "probe_media_file", AsyncMock(return_value={}))
    monkeypatch.setattr(video_import, "asyncio", Mock(sleep=sleep))
    result = await plugin.handle_completed_download(
        download_context={"media_item": item},
        files=[tmp_path / "example.mkv"],
        db=db_session,
    )
    assert not result["success"]
    assert plugin.probe_media_file.await_count == 4
    assert sleep.await_args_list == [call(1), call(2), call(4)]
    assert item.availability_status != AvailabilityStatus.AVAILABLE
    assert await db_session.scalar(select(MediaFile)) is None
