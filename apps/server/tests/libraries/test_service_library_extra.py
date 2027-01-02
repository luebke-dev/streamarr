"""Additional tests for LibraryService – covers uncovered lines."""

import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.libraries.services.library import LibraryService
from streamarr.modules.media.models.media import (
    MediaType,
)


class MockPlugin:
    """Mock plugin for testing."""

    def __init__(self, library_type="MOVIES"):
        self.library_type = library_type

    async def get_default_path(self):
        return f"/library/{self.library_type.lower()}"

    async def validate_path(self, path):
        return True

    async def initialize_library(self, path):
        pass

    async def get_library_stats(self, path):
        return {"total_items": 42, "total_size": 1024000}

    async def scan_library(self, path):
        return [{"path": f"{path}/movie1.mp4", "size": 1000}]

    async def match_media(self, file_info):
        return {"title": "Test Movie", "external_id": "12345", "provider": "tmdb"}


# ---------------------------------------------------------------------------
# update_library with settings (line 171)
# ---------------------------------------------------------------------------


class TestUpdateLibrarySettings:
    @pytest.mark.asyncio
    async def test_update_library_settings_json(self, db_session: AsyncSession):
        """update_library serializes settings to JSON (line 171)."""
        service = LibraryService(db_session)

        with patch.object(service, "get_plugin", return_value=MockPlugin("MOVIES")):
            library = await service.create_library(
                name="Test",
                type="MOVIES",
                plugin_id="movies",
                path="/data/test",
            )

        updated = await service.update_library(
            library.guid,
            settings={"quality": "1080p", "language": "en"},
        )

        assert updated is not None
        assert '"quality"' in updated.settings
        assert '"1080p"' in updated.settings


# ---------------------------------------------------------------------------
# initialize_default_libraries (lines 219-243)
# ---------------------------------------------------------------------------


class TestInitializeDefaultLibraries:
    @pytest.mark.asyncio
    async def test_defaults_are_inactive_and_idempotent(self, db_session):
        service = LibraryService(db_session)
        with patch.object(service, "create_library", new_callable=AsyncMock) as manual:
            created = await service.initialize_default_libraries()
            assert {row.type for row in created} == set(service._plugins)
            assert all(not row.enabled for row in created)
            assert await service.initialize_default_libraries() == []
            assert not await service.list_visible_libraries(include_disabled=True)
            manual.assert_not_called()

    @pytest.mark.asyncio
    async def test_existing_paths_and_activation_survive_restart(self, db_session):
        from streamarr.modules.libraries.services.library import LibraryConfigService

        service = LibraryService(db_session)
        config = LibraryConfigService(db_session)
        service._plugins = {"MOVIES": service._plugins["MOVIES"]}
        [row] = await service.initialize_default_libraries()
        row.path = "/mnt/films"
        await db_session.commit()
        assert await config.read_type_settings("plugin.movies", {}) == {
            "library_path": "/mnt/films", "enable_library": False,
        }
        await config.write_type_settings("plugin.movies", {"enable_library": True})
        assert await service.get_library_by_type("MOVIES") is row
        assert row.path == "/mnt/films"
        await config.write_type_settings("plugin.movies", {"library_path": "/new/films"})
        assert row.enabled and row.path == "/new/films"
        await config.write_type_settings("plugin.movies", {"enable_library": False})
        assert await service.initialize_default_libraries() == []
        assert await service.get_library_by_type("MOVIES") is None
        assert await config.read_type_settings("plugin.movies", {}) == {
            "library_path": "/new/films", "enable_library": False,
        }

    @pytest.mark.asyncio
    async def test_library_edits_keep_permissions_and_scanner_in_sync(self, db_session):
        from streamarr.modules.libraries.services.library import LibraryConfigService
        from streamarr.modules.settings.services.store import SettingsService

        service = LibraryService(db_session)
        service._plugins = {"BOOKS": service._plugins["BOOKS"]}
        [books] = await service.initialize_default_libraries()
        settings = SettingsService(db_session)
        config = LibraryConfigService(db_session)
        assert not await settings.is_library_enabled("books")
        await config.write_type_settings(
            "plugin.books", {"enable_library": True, "library_path": "/mnt/books"}
        )
        assert await settings.is_library_enabled("books")
        assert await config.read_type_settings("plugin.books", {}) == {
            "library_path": "/mnt/books", "enable_library": True,
        }
        await service.update_library(books.guid, enabled=False)
        assert not (await config.read_type_settings("plugin.books", {}))[
            "enable_library"
        ]
        assert not await settings.is_library_enabled("books")
        assert await service.initialize_default_libraries() == []
        assert books.path == "/mnt/books"

    @pytest.mark.asyncio
    async def test_one_faulty_plugin_does_not_block_others(self, db_session):
        service = LibraryService(db_session)
        service._plugins = {
            "BROKEN": MagicMock(get_name=MagicMock(side_effect=ValueError("broken plugin"))),
            "MOVIES": service._plugins["MOVIES"],
        }
        [row] = await service.initialize_default_libraries()
        assert row.type == "MOVIES"


# ---------------------------------------------------------------------------
# create_media_item with library_guid but not found (line 272)
# ---------------------------------------------------------------------------


class TestCreateMediaItemLibraryNotFound:
    @pytest.mark.asyncio
    async def test_create_media_item_library_not_found(self, db_session: AsyncSession):
        """create_media_item raises when library_guid is invalid."""
        service = LibraryService(db_session)
        with pytest.raises(ValueError, match="Library not found"):
            await service.create_media_item(
                title="Test",
                library_guid=uuid.uuid4(),
            )


# ---------------------------------------------------------------------------
# get_library_stats with no plugin (line 365)
# ---------------------------------------------------------------------------


class TestLibraryStatsNoPlugin:
    @pytest.mark.asyncio
    async def test_get_library_stats_no_plugin(self, db_session: AsyncSession):
        """get_library_stats returns None when no plugin found."""
        service = LibraryService(db_session)

        with patch.object(service, "get_plugin", return_value=MockPlugin("MOVIES")):
            library = await service.create_library(
                name="Test",
                type="MOVIES",
                plugin_id="movies",
                path="/data/test",
            )

        with patch.object(service, "get_plugin", return_value=None):
            stats = await service.get_library_stats(library.guid)

        assert stats is None


# ---------------------------------------------------------------------------
# scan_library_for_media: no plugin (line 604)
# ---------------------------------------------------------------------------


class TestScanLibraryNoPlugin:
    @pytest.mark.asyncio
    async def test_scan_library_no_plugin(self, db_session: AsyncSession):
        """scan_library_for_media raises when no plugin found."""
        service = LibraryService(db_session)

        with patch.object(service, "get_plugin", return_value=MockPlugin("MOVIES")):
            library = await service.create_library(
                name="Test",
                type="MOVIES",
                plugin_id="movies",
                path="/data/test",
            )

        with patch.object(service, "get_plugin", return_value=None):
            with pytest.raises(ValueError, match="No plugin found"):
                await service.scan_library_for_media(library.guid)


# ---------------------------------------------------------------------------
# match_media_with_metadata: library not found (line 629), no plugin (line 633)
# ---------------------------------------------------------------------------


class TestMatchMediaMetadata:
    @pytest.mark.asyncio
    async def test_match_media_library_not_found(self, db_session: AsyncSession):
        """match_media_with_metadata returns None when library not found."""
        service = LibraryService(db_session)
        result = await service.match_media_with_metadata(
            uuid.uuid4(), {"path": "/test.mp4"}
        )
        assert result is None

    @pytest.mark.asyncio
    async def test_match_media_no_plugin(self, db_session: AsyncSession):
        """match_media_with_metadata returns None when no plugin."""
        service = LibraryService(db_session)

        with patch.object(service, "get_plugin", return_value=MockPlugin("MOVIES")):
            library = await service.create_library(
                name="Test",
                type="MOVIES",
                plugin_id="movies",
                path="/data/test",
            )

        with patch.object(service, "get_plugin", return_value=None):
            result = await service.match_media_with_metadata(
                library.guid, {"path": "/test.mp4"}
            )

        assert result is None


# ---------------------------------------------------------------------------
# Release scoring is a read operation.
# ---------------------------------------------------------------------------


class TestRescoreReleases:
    @pytest.fixture
    def movie(self):
        from datetime import UTC, datetime

        from streamarr.modules.media.models.media import MediaItem, MediaRelease

        item = MediaItem(guid=uuid.uuid4(), title="Movie", media_type=MediaType.MOVIES)
        item.releases = [
            MediaRelease(
                guid=uuid.uuid4(), media_item_guid=item.guid, title="Movie.1080p",
                score=50, created_at=datetime.now(UTC), links=[],
            )
        ]
        return item

    async def test_rescore_empty_releases(self, db_session, movie):
        service = LibraryService(db_session)
        assert await service.rescore_releases(movie, []) == []

    async def test_rescore_no_scoring_plugin(self, db_session, movie):
        service = LibraryService(db_session)
        with patch.object(service, "get_plugin", return_value=None):
            result = await service.rescore_releases(movie, movie.releases)
        assert result[0].guid == movie.releases[0].guid
        assert result[0].score == 50

    async def test_rescore_with_allowed_languages(self, db_session, movie):
        from streamarr.modules.settings.services.store import SettingsService

        service = LibraryService(db_session)
        await SettingsService(db_session).set("plugin.movies.allowed_languages", ["en", "de"])
        plugin = AsyncMock()
        plugin.extract_release_metadata.return_value = {"resolution": "1080p"}
        plugin.score_release.return_value = 75
        with patch.object(service, "get_plugin", return_value=plugin):
            result = await service.rescore_releases(movie, movie.releases)
        assert plugin.score_release.await_args.args[1]["allowed_languages"] == ["en", "de"]
        assert result[0].score == 75
        assert movie.releases[0].score == 50

    async def test_rescore_read_only_preserves_provider_metadata(self, db_session, movie):
        service = LibraryService(db_session)
        movie.releases[0].release_metadata = {"quality": "provider"}
        plugin = AsyncMock()
        plugin.score_release.return_value = 80
        with (
            patch.object(service, "get_plugin", return_value=plugin),
            patch.object(db_session, "commit") as commit,
            patch.object(db_session, "rollback") as rollback,
        ):
            result = await service.rescore_releases(movie, movie.releases)
        assert result[0].score == 80
        assert result[0].release_metadata == {"quality": "provider"}
        assert result[0].release_metadata is not movie.releases[0].release_metadata
        plugin.extract_release_metadata.assert_not_awaited()
        commit.assert_not_awaited()
        rollback.assert_not_awaited()

    async def test_rescore_scoring_error(self, db_session, movie):
        service = LibraryService(db_session)
        plugin = AsyncMock()
        plugin.extract_release_metadata.side_effect = ValueError("parse error")
        with patch.object(service, "get_plugin", return_value=plugin):
            result = await service.rescore_releases(movie, movie.releases)
        assert result[0].score == 50
        assert result[0].release_metadata is None


# ---------------------------------------------------------------------------
# update_media_item not found (line 465)
# ---------------------------------------------------------------------------


class TestUpdateMediaItemNotFound:
    @pytest.mark.asyncio
    async def test_update_media_item_not_found(self, db_session: AsyncSession):
        """update_media_item returns None for nonexistent item."""
        service = LibraryService(db_session)
        result = await service.update_media_item(uuid.uuid4(), title="New")
        assert result is None
