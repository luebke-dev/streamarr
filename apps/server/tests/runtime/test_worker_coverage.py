"""Worker integration tests with isolated provider and queue boundaries."""

import uuid
from contextlib import asynccontextmanager
from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from streamarr.modules.media.models.media import (
    MediaExternalId,
    MediaFile,
    MediaItem,
    MediaRelease,
    MediaReleaseLink,
    MediaType,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_media_item(**overrides):
    """Create a mock MediaItem with sensible defaults."""
    guid = overrides.pop("guid", uuid.uuid4())
    mi = MagicMock(spec=MediaItem)
    mi.guid = guid
    mi.title = overrides.get("title", "Test Item")
    mi.original_title = overrides.get("original_title", None)
    mi.description = overrides.get("description", None)
    mi.media_type = overrides.get("media_type", MediaType.MOVIES)
    mi.release_date = overrides.get("release_date", date(2024, 1, 1))
    mi.poster_path = overrides.get("poster_path", "/poster.jpg")
    mi.backdrop_path = overrides.get("backdrop_path", "/backdrop.jpg")
    mi.parent_guid = overrides.get("parent_guid", None)
    mi.parent = overrides.get("parent")
    mi.sequence_number = overrides.get("sequence_number", None)
    mi.extra_data = overrides.get("extra_data", None)
    mi.library_guid = overrides.get("library_guid", uuid.uuid4())
    mi.releases = overrides.get("releases", [])
    mi.external_ids = overrides.get("external_ids", [])
    mi.last_searched_at = overrides.get("last_searched_at", None)
    mi.updated_at = overrides.get("updated_at", None)
    mi.tagline = overrides.get("tagline", None)
    return mi


def _make_ext_id(provider, external_id, media_item_guid=None):
    ext = MagicMock(spec=MediaExternalId)
    ext.provider = provider
    ext.external_id = external_id
    ext.media_item_guid = media_item_guid or uuid.uuid4()
    return ext


def _make_release(title="Test.Release.720p", links=None, blacklisted_reason=None):
    r = MagicMock(spec=MediaRelease)
    r.guid = uuid.uuid4()
    r.title = title
    r.links = links or []
    r.blacklisted_reason = blacklisted_reason
    return r


def _make_release_link(link="http://example.com/nzb", link_type="nzb"):
    rl = MagicMock(spec=MediaReleaseLink)
    rl.guid = uuid.uuid4()
    rl.link = link
    rl.link_type = link_type
    return rl


def _mock_episode_search(session, episode, season, show):
    episode.parent = season
    session.get.return_value = season
    item_result = MagicMock()
    item_result.scalar_one_or_none.return_value = episode
    show_result = MagicMock()
    show_result.unique.return_value.scalar_one_or_none.return_value = show
    results = iter([item_result, show_result])
    session.execute.side_effect = lambda *args, **kwargs: next(results, session.execute.return_value)


def _mock_session():
    """Return an AsyncMock that behaves like an async db session."""
    session = AsyncMock()
    session.add = MagicMock()
    session.commit = AsyncMock()
    session.flush = AsyncMock()
    session.refresh = AsyncMock()
    session.delete = AsyncMock()

    # For select queries, return a result mock
    result_mock = MagicMock()
    result_mock.scalar_one_or_none.return_value = None
    result_mock.scalars.return_value.first.return_value = None
    result_mock.scalars.return_value.all.return_value = []
    session.execute = AsyncMock(return_value=result_mock)
    session.get = AsyncMock(return_value=None)
    return session


@asynccontextmanager
async def _fake_session_ctx(session):
    yield session


# ---------------------------------------------------------------------------
# _parse_spotify_date
# ---------------------------------------------------------------------------


class TestParseSpotifyDate:
    def test_yyyy(self):
        from streamarr.shared.dates import parse_spotify_date as _parse_spotify_date
        assert _parse_spotify_date("2024") == date(2024, 1, 1)

    def test_yyyy_mm(self):
        from streamarr.shared.dates import parse_spotify_date as _parse_spotify_date
        assert _parse_spotify_date("2024-06") == date(2024, 6, 1)

    def test_yyyy_mm_dd(self):
        from streamarr.shared.dates import parse_spotify_date as _parse_spotify_date
        assert _parse_spotify_date("2024-06-15") == date(2024, 6, 15)

    def test_none(self):
        from streamarr.shared.dates import parse_spotify_date as _parse_spotify_date
        assert _parse_spotify_date(None) is None

    def test_invalid(self):
        from streamarr.shared.dates import parse_spotify_date as _parse_spotify_date
        assert _parse_spotify_date("not-a-date") is None


# ---------------------------------------------------------------------------
# refresh_downloads
# ---------------------------------------------------------------------------


class TestRefreshDownloads:
    @pytest.mark.asyncio
    async def test_happy_path(self):
        from streamarr.modules.downloads.tasks import refresh_downloads

        usenet = SimpleNamespace(type="usenet_downloader", guid=uuid.uuid4())
        torrent = SimpleNamespace(type="torrent_downloader", guid=uuid.uuid4())
        retired = SimpleNamespace(type="deluge", guid=uuid.uuid4())

        mock_dl_service = AsyncMock()
        mock_dl_service.get_all = AsyncMock(return_value=[usenet, torrent, retired])

        session = _mock_session()

        with (
            patch("streamarr.modules.downloads.tasks.sessionmanager") as sm,
            patch("streamarr.modules.downloads.tasks.DownloaderService", return_value=mock_dl_service),
            patch("streamarr.modules.downloads.tasks.refresh_downloader") as mock_refresh,
            patch("streamarr.modules.downloads.jobs.downloads.asyncio.sleep", new_callable=AsyncMock) as mock_sleep,
        ):
            sm.session.return_value = _fake_session_ctx(session)
            mock_refresh.kiq = AsyncMock()

            await refresh_downloads()

            # Only Usenet needs live progress polling.
            assert mock_refresh.kiq.await_count == 6
            assert all(
                call.args == (str(usenet.guid),) for call in mock_refresh.kiq.await_args_list
            )
            # sleep called 5 times (not after last iteration)
            assert mock_sleep.await_count == 5

    @pytest.mark.asyncio
    async def test_error_handling(self):
        from streamarr.modules.downloads.tasks import refresh_downloads

        with patch("streamarr.modules.downloads.tasks.sessionmanager") as sm:
            sm.session.return_value = _fake_session_ctx(AsyncMock(side_effect=Exception("db fail")))
            # The session itself raises inside __aenter__, but actually
            # we need the context manager to work, so let's make DownloaderService fail
            session = _mock_session()
            sm.session.return_value = _fake_session_ctx(session)

            with patch("streamarr.modules.downloads.tasks.DownloaderService", side_effect=Exception("svc fail")):
                with pytest.raises(Exception, match="svc fail"):
                    await refresh_downloads()


# ---------------------------------------------------------------------------
# import_movie
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("kind,task,provider", [
    (MediaType.MOVIES, "import_movie", "movie"),
    (MediaType.SHOWS, "import_show", "tv"),
    (MediaType.GAMES, "import_game", "game"),
])
@pytest.mark.parametrize("scenario", ["ok", "missing", "no_key", "duplicate", "bad_date", "error"])
async def test_import_provider(kind, task, provider, scenario, monkeypatch):
    from streamarr.modules.metadata import tasks as worker
    from streamarr.modules.metadata.providers.base import NormalizedMetadata
    from streamarr.modules.metadata.services.metadata_refresh import MetadataService

    db = _mock_session()
    plugin = AsyncMock()
    service = AsyncMock()
    item = _make_media_item(media_type=kind)
    service.create_media_item.return_value = item
    service.get_by_external_id.return_value = item if scenario == "duplicate" else None
    db.scalar.return_value = item.guid if scenario == "duplicate" else None
    plugin.get_normalized_details.return_value = NormalizedMetadata(
        title=None if scenario == "missing" else "Sample",
        release_date="bad" if scenario == "bad_date" else "2025-01-03",
    )
    if scenario == "error":
        plugin.get_normalized_details.side_effect = RuntimeError("provider unavailable")
    key = None if scenario == "no_key" else "key"
    monkeypatch.setattr(worker, "sessionmanager", SimpleNamespace(session=lambda: _fake_session_ctx(db)))
    monkeypatch.setattr(worker, "get_tmdb_api_key", AsyncMock(return_value=key))
    monkeypatch.setattr(worker.SettingsService, "get_igdb_credentials", AsyncMock(return_value=(key, key)))
    monkeypatch.setattr(worker, "TMDB", lambda **kwargs: plugin)
    monkeypatch.setattr("streamarr.integrations.igdb.provider.IGDB", lambda **kwargs: plugin)
    monkeypatch.setattr("streamarr.modules.media.services.media.MediaService", lambda db: service)
    monkeypatch.setattr(MetadataService, "_refresh_translations", AsyncMock())
    notify = AsyncMock()
    overlay = AsyncMock()
    monkeypatch.setattr(worker, "_notify_import", notify)
    monkeypatch.setattr(worker, "_queue_overlay_render", overlay)
    if scenario == "error":
        with pytest.raises(RuntimeError, match="provider unavailable"):
            await getattr(worker, task)(42)
    else:
        await getattr(worker, task)(42)
    if scenario in ("no_key", "duplicate"):
        plugin.get_normalized_details.assert_not_awaited()
    if scenario == "no_key":
        plugin.close.assert_not_awaited()
    else:
        plugin.close.assert_awaited_once()
    if scenario in ("ok", "bad_date"):
        plugin.get_normalized_details.assert_awaited_once_with(42, provider)
        kwargs = service.create_media_item.await_args.kwargs
        assert kwargs["media_type"] == kind
        assert kwargs["release_date"] == (None if scenario == "bad_date" else date(2025,1,3))
        assert service.add_external_id.await_args.kwargs["external_id"] == "42"
        db.commit.assert_awaited_once()
        notify.assert_awaited_once()
        assert overlay.await_count == int(kind != MediaType.GAMES)
    else:
        notify.assert_not_awaited()
        service.create_media_item.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["artist", "album"])
@pytest.mark.parametrize("scenario", ["duplicate", "disabled", "no_client", "missing", "error", "ok"])
async def test_music_import(kind, scenario, monkeypatch):
    from streamarr.modules.metadata import tasks as worker
    from streamarr.integrations.spotify.music_import import SpotifyMusicImportService

    db = _mock_session()
    service = SpotifyMusicImportService(db)
    service.collection.media = AsyncMock()
    service.collection.reference = AsyncMock(return_value=_make_media_item())
    service.collection.select_album = AsyncMock()
    service._import_track = AsyncMock()
    service.media_service.get_by_external_id.return_value = _make_media_item() if scenario == "duplicate" else None
    service.media_service.create_media_item.return_value = _make_media_item()
    service._ensure_music_library = AsyncMock(return_value=scenario != "disabled")
    client = AsyncMock()
    details = getattr(client, f"get_{kind}_details")
    details.return_value = None if scenario == "missing" else {"name": "Sample", "artists": [], "tracks": {"items": []}}
    if scenario == "error":
        details.side_effect = RuntimeError("offline")
    client.get_album_tracks.return_value = [{"name":"Example","id":"recording"}]
    client.get_artist_albums.return_value = [{"id":"a"}, {}, {"id":"b"}]
    service._get_spotify_client = AsyncMock(return_value=None if scenario == "no_client" else client)
    monkeypatch.setattr(worker, "sessionmanager", SimpleNamespace(session=lambda: _fake_session_ctx(db)))
    monkeypatch.setattr("streamarr.integrations.spotify.music_import.SpotifyMusicImportService", lambda db: service)
    queue = AsyncMock()
    monkeypatch.setattr(worker.import_album, "kiq", queue)
    if scenario == "error":
        with pytest.raises(RuntimeError, match="offline"):
            await getattr(worker, f"import_{kind}")("track")
    else:
        await getattr(worker, f"import_{kind}")("track")
    if scenario in {"duplicate","disabled","no_client"}:
        details.assert_not_awaited()
    else:
        client.close.assert_awaited_once()
    if scenario == "ok":
        service.collection.reference.assert_awaited_once()
        db.commit.assert_awaited_once()
        if kind == "album":
            client.get_album_tracks.assert_awaited_once_with("track")
            service._import_track.assert_awaited_once()
    else:
        service.collection.reference.assert_not_awaited()
    assert [call.args[0] for call in queue.await_args_list] == (["a","b"] if kind == "artist" and scenario == "ok" else [])


class TestSearchMediaItemReleases:
    @pytest.mark.asyncio
    async def test_movie_happy_path(self):
        from streamarr.modules.acquisition.tasks import search_media_item_releases

        session = _mock_session()

        media_item = _make_media_item(
            title="Test Movie",
            media_type=MediaType.MOVIES,
            release_date=date(2024, 1, 1),
        )
        media_item.external_ids = [
            _make_ext_id("tmdb", "12345"),
            _make_ext_id("imdb", "tt1234567"),
        ]
        media_item.releases = []

        result_mock = MagicMock()
        result_mock.scalar_one_or_none.return_value = media_item
        session.execute = AsyncMock(return_value=result_mock)

        mock_indexer_service = AsyncMock()
        releases_data = [
            {
                "title": "Test.Movie.2024.720p",
                "size": 1000,
                "quality": "720p",
                "link": "http://example.com/nzb1",
                "indexer_guid": str(uuid.uuid4()),
                "publish_date": None,
            },
        ]
        mock_indexer_service.search_movies = AsyncMock(return_value=releases_data)

        mock_matcher_result = SimpleNamespace(match_type="title_year", score=0.9)
        mock_plugin = AsyncMock()
        mock_plugin.extract_release_metadata = AsyncMock(return_value={"resolution": "720p"})

        mock_redis_service = AsyncMock()

        with (
            patch("streamarr.modules.acquisition.tasks.sessionmanager") as sm,
            patch("streamarr.modules.acquisition.services.release_search.IndexerService", return_value=mock_indexer_service),
            patch(
                "streamarr.modules.acquisition.services.release_matcher.ReleaseMatcher.filter_matching_releases",
                return_value=[(releases_data[0], mock_matcher_result)],
            ),
            patch("streamarr.modules.acquisition.services.release_search.get_plugin_instance", return_value=mock_plugin),
            patch("streamarr.modules.acquisition.tasks.auto_download_media_item") as mock_auto_dl,
            patch("streamarr.infrastructure.messaging.redis_event.get_redis_event_service", return_value=mock_redis_service),
        ):
            sm.session.return_value = _fake_session_ctx(session)
            mock_auto_dl.kiq = AsyncMock()

            await search_media_item_releases(str(media_item.guid), str(uuid.uuid4()))

            mock_indexer_service.search_movies.assert_awaited()
            # Auto-download is no longer triggered by search — only by Play
            mock_auto_dl.kiq.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_media_item_not_found(self):
        from streamarr.modules.acquisition.tasks import search_media_item_releases

        session = _mock_session()
        result_mock = MagicMock()
        result_mock.scalar_one_or_none.return_value = None
        session.execute = AsyncMock(return_value=result_mock)

        with patch("streamarr.modules.acquisition.tasks.sessionmanager") as sm:
            sm.session.return_value = _fake_session_ctx(session)
            await search_media_item_releases(str(uuid.uuid4()))

    @pytest.mark.asyncio
    async def test_already_has_releases_with_links(self):
        from streamarr.modules.acquisition.tasks import search_media_item_releases

        session = _mock_session()

        link = _make_release_link()
        release = _make_release(links=[link])
        media_item = _make_media_item(media_type=MediaType.MOVIES, releases=[release])
        media_item.external_ids = [_make_ext_id("tmdb", "123")]

        result_mock = MagicMock()
        result_mock.scalar_one_or_none.return_value = media_item
        session.execute = AsyncMock(return_value=result_mock)

        with patch("streamarr.modules.acquisition.tasks.sessionmanager") as sm:
            sm.session.return_value = _fake_session_ctx(session)
            await search_media_item_releases(str(media_item.guid))

    @pytest.mark.asyncio
    async def test_unsupported_media_type(self):
        from streamarr.modules.acquisition.tasks import search_media_item_releases

        session = _mock_session()
        media_item = _make_media_item(media_type=MediaType.GAMES)
        media_item.external_ids = []
        media_item.releases = []

        result_mock = MagicMock()
        result_mock.scalar_one_or_none.return_value = media_item
        session.execute = AsyncMock(return_value=result_mock)

        with patch("streamarr.modules.acquisition.tasks.sessionmanager") as sm:
            sm.session.return_value = _fake_session_ctx(session)
            await search_media_item_releases(str(media_item.guid))

    @pytest.mark.asyncio
    async def test_show_root_skipped(self):
        """Root show (no parent) should be skipped."""
        from streamarr.modules.acquisition.tasks import search_media_item_releases

        session = _mock_session()
        media_item = _make_media_item(
            media_type=MediaType.SHOWS,
            parent_guid=None,
        )
        media_item.external_ids = [_make_ext_id("tmdb", "123")]
        media_item.releases = []

        result_mock = MagicMock()
        result_mock.scalar_one_or_none.return_value = media_item
        session.execute = AsyncMock(return_value=result_mock)

        with patch("streamarr.modules.acquisition.tasks.sessionmanager") as sm:
            sm.session.return_value = _fake_session_ctx(session)
            await search_media_item_releases(str(media_item.guid))

    @pytest.mark.asyncio
    async def test_no_tmdb_id_for_movie(self):
        from streamarr.modules.acquisition.tasks import search_media_item_releases

        session = _mock_session()
        media_item = _make_media_item(media_type=MediaType.MOVIES)
        media_item.external_ids = []  # No TMDB ID
        media_item.releases = []

        result_mock = MagicMock()
        result_mock.scalar_one_or_none.return_value = media_item
        session.execute = AsyncMock(return_value=result_mock)

        with patch("streamarr.modules.acquisition.tasks.sessionmanager") as sm:
            sm.session.return_value = _fake_session_ctx(session)
            await search_media_item_releases(str(media_item.guid))

    @pytest.mark.asyncio
    async def test_episode_search(self):
        """Test search for a show episode (with parent chain)."""
        from streamarr.modules.acquisition.tasks import search_media_item_releases

        session = _mock_session()

        show_guid = uuid.uuid4()
        season_guid = uuid.uuid4()
        episode_guid = uuid.uuid4()

        # The episode (media_item being searched)
        episode = _make_media_item(
            guid=episode_guid,
            title="Pilot",
            media_type=MediaType.EPISODES,
            parent_guid=season_guid,
            sequence_number=1,
        )
        episode.external_ids = [_make_ext_id("tmdb", "6001")]
        episode.releases = []

        # Season
        season = _make_media_item(
            guid=season_guid,
            title="Season 1",
            media_type=MediaType.SEASONS,
            parent_guid=show_guid,
            sequence_number=1,
        )
        season.external_ids = []

        # Show (root)
        show = _make_media_item(
            guid=show_guid,
            title="Test Show",
            media_type=MediaType.SHOWS,
            parent_guid=None,
        )
        show.external_ids = [
            _make_ext_id("tvdb", "99999"),
            _make_ext_id("imdb", "tt8888888"),
        ]

        _mock_episode_search(session, episode, season, show)

        mock_indexer_service = AsyncMock()
        releases_data = [
            {
                "title": "Test.Show.S01E01.720p",
                "size": 500,
                "quality": "720p",
                "link": "http://example.com/nzb2",
                "indexer_guid": str(uuid.uuid4()),
                "publish_date": None,
            },
        ]
        mock_indexer_service.search_shows = AsyncMock(return_value=releases_data)

        mock_matcher_result = SimpleNamespace(match_type="season_episode", score=0.95)
        mock_plugin = AsyncMock()
        mock_plugin.extract_release_metadata = AsyncMock(return_value={"resolution": "720p"})

        mock_redis_service = AsyncMock()

        with (
            patch("streamarr.modules.acquisition.tasks.sessionmanager") as sm,
            patch("streamarr.modules.acquisition.services.release_search.IndexerService", return_value=mock_indexer_service),
            patch(
                "streamarr.modules.acquisition.services.release_matcher.ReleaseMatcher.filter_matching_releases",
                return_value=[(releases_data[0], mock_matcher_result)],
            ),
            patch("streamarr.modules.acquisition.services.release_search.get_plugin_instance", return_value=mock_plugin),
            patch("streamarr.modules.acquisition.tasks.auto_download_media_item") as mock_auto_dl,
            patch("streamarr.infrastructure.messaging.redis_event.get_redis_event_service", return_value=mock_redis_service),
        ):
            sm.session.return_value = _fake_session_ctx(session)
            mock_auto_dl.kiq = AsyncMock()

            await search_media_item_releases(str(episode_guid))

            mock_indexer_service.search_shows.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_song_search(self):
        """Search by artist and song through active music indexers."""
        from streamarr.modules.acquisition.tasks import search_media_item_releases

        session = _mock_session()

        song = _make_media_item(
            title="Test Song",
            media_type=MediaType.SONGS,
            description="Test Artist",
        )
        song.external_ids = [_make_ext_id("spotify", "spotify123")]
        song.releases = []

        result_mock = MagicMock()
        result_mock.scalar_one_or_none.return_value = song
        session.execute = AsyncMock(return_value=result_mock)

        mock_indexer_service = AsyncMock()
        releases_data = [
            {
                "title": "Test Artist - Test Song",
                "size": 10,
                "link": "https://music.example/song.nzb",
                "indexer_guid": None,
                "publish_date": None,
            },
        ]
        mock_indexer_service.search_music_releases = AsyncMock(return_value=releases_data)

        mock_redis_service = AsyncMock()

        with (
            patch("streamarr.modules.acquisition.tasks.sessionmanager") as sm,
            patch("streamarr.modules.acquisition.services.release_search.IndexerService", return_value=mock_indexer_service),
            patch("streamarr.modules.acquisition.services.release_search.get_plugin_instance", return_value=None),
            patch("streamarr.modules.acquisition.tasks.auto_download_media_item") as mock_auto_dl,
            patch("streamarr.infrastructure.messaging.redis_event.get_redis_event_service", return_value=mock_redis_service),
        ):
            sm.session.return_value = _fake_session_ctx(session)
            mock_auto_dl.kiq = AsyncMock()

            await search_media_item_releases(str(song.guid))

            mock_indexer_service.search_music_releases.assert_awaited()

    @pytest.mark.asyncio
    async def test_no_spotify_id_for_song(self):
        from streamarr.modules.acquisition.tasks import search_media_item_releases

        session = _mock_session()
        song = _make_media_item(media_type=MediaType.SONGS)
        song.external_ids = []  # No Spotify ID
        song.releases = []

        result_mock = MagicMock()
        result_mock.scalar_one_or_none.return_value = song
        session.execute = AsyncMock(return_value=result_mock)

        with patch("streamarr.modules.acquisition.tasks.sessionmanager") as sm:
            sm.session.return_value = _fake_session_ctx(session)
            await search_media_item_releases(str(song.guid))

    @pytest.mark.asyncio
    async def test_release_with_links_array(self):
        """Test release data that has 'links' array instead of single 'link'."""
        from streamarr.modules.acquisition.tasks import search_media_item_releases

        session = _mock_session()

        media_item = _make_media_item(
            title="Movie Links",
            media_type=MediaType.MOVIES,
            release_date=date(2024, 1, 1),
        )
        media_item.external_ids = [_make_ext_id("tmdb", "123")]
        media_item.releases = []

        result_mock = MagicMock()
        result_mock.scalar_one_or_none.return_value = media_item
        session.execute = AsyncMock(return_value=result_mock)

        mock_indexer_service = AsyncMock()
        releases_data = [
            {
                "title": "Movie.Links.720p",
                "size": 1000,
                "links": [
                    {"link": "http://example.com/nzb1", "link_type": "nzb"},
                    {"link": "http://example.com/torrent1", "link_type": "torrent"},
                ],
                "indexer_guid": str(uuid.uuid4()),
                "publish_date": None,
            },
        ]
        mock_indexer_service.search_movies = AsyncMock(return_value=releases_data)

        mock_matcher_result = SimpleNamespace(match_type="title_year", score=0.9)
        mock_plugin = AsyncMock()
        mock_plugin.extract_release_metadata = AsyncMock(return_value=None)

        mock_redis_service = AsyncMock()

        with (
            patch("streamarr.modules.acquisition.tasks.sessionmanager") as sm,
            patch("streamarr.modules.acquisition.services.release_search.IndexerService", return_value=mock_indexer_service),
            patch(
                "streamarr.modules.acquisition.services.release_matcher.ReleaseMatcher.filter_matching_releases",
                return_value=[(releases_data[0], mock_matcher_result)],
            ),
            patch("streamarr.modules.acquisition.services.release_search.get_plugin_instance", return_value=mock_plugin),
            patch("streamarr.modules.acquisition.tasks.auto_download_media_item") as mock_auto_dl,
            patch("streamarr.infrastructure.messaging.redis_event.get_redis_event_service", return_value=mock_redis_service),
        ):
            sm.session.return_value = _fake_session_ctx(session)
            mock_auto_dl.kiq = AsyncMock()

            await search_media_item_releases(str(media_item.guid))

    @pytest.mark.asyncio
    async def test_category_hints(self):
        """Test language and resolution hints from category."""
        from streamarr.modules.acquisition.tasks import search_media_item_releases

        session = _mock_session()

        media_item = _make_media_item(
            title="Hint Movie",
            media_type=MediaType.MOVIES,
            release_date=date(2024, 1, 1),
        )
        media_item.external_ids = [_make_ext_id("tmdb", "123")]
        media_item.releases = []

        result_mock = MagicMock()
        result_mock.scalar_one_or_none.return_value = media_item
        session.execute = AsyncMock(return_value=result_mock)

        mock_indexer_service = AsyncMock()
        releases_data = [
            {
                "title": "Hint.Movie.720p",
                "size": 1000,
                "link": "http://example.com/nzb",
                "indexer_guid": str(uuid.uuid4()),
                "publish_date": None,
                "_category_lang_hints": ["German"],
                "_category_res_hints": ["1080p"],
            },
        ]
        mock_indexer_service.search_movies = AsyncMock(return_value=releases_data)

        mock_matcher_result = SimpleNamespace(match_type="title_year", score=0.9)

        # Mock plugin that returns metadata WITHOUT resolution (so hint applies)
        mock_plugin = AsyncMock()
        mock_plugin.extract_release_metadata = AsyncMock(return_value={"codec": "x264"})

        mock_redis_service = AsyncMock()

        # Mock ReleaseParser.LANGUAGE_PATTERN to not match the title
        mock_pattern = MagicMock()
        mock_pattern.search.return_value = None

        with (
            patch("streamarr.modules.acquisition.tasks.sessionmanager") as sm,
            patch("streamarr.modules.acquisition.services.release_search.IndexerService", return_value=mock_indexer_service),
            patch(
                "streamarr.modules.acquisition.services.release_matcher.ReleaseMatcher.filter_matching_releases",
                return_value=[(releases_data[0], mock_matcher_result)],
            ),
            patch("streamarr.modules.acquisition.services.release_search.get_plugin_instance", return_value=mock_plugin),
            patch("streamarr.modules.acquisition.tasks.auto_download_media_item") as mock_auto_dl,
            patch("streamarr.infrastructure.messaging.redis_event.get_redis_event_service", return_value=mock_redis_service),
            patch("streamarr.modules.acquisition.parsers.release_parser.ReleaseParser.LANGUAGE_PATTERN", mock_pattern),
        ):
            sm.session.return_value = _fake_session_ctx(session)
            mock_auto_dl.kiq = AsyncMock()

            await search_media_item_releases(str(media_item.guid))


# ---------------------------------------------------------------------------
# auto_download_media_item
# ---------------------------------------------------------------------------


class TestAutoDownloadMediaItem:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("kind,task", [
        (MediaType.MOVIES, "add_download"),
        (MediaType.SONGS, "add_music_download"),
        (MediaType.ALBUMS, "add_music_download"),
        (MediaType.SHOWS, "add_show_download"),
        (MediaType.EPISODES, "add_show_download"),
    ])
    async def test_dispatch_selected_release(self, kind, task, monkeypatch):
        from streamarr.modules.downloads import tasks as worker
        from streamarr.modules.acquisition.services.auto_download import AutoDownloadService

        session = _mock_session()
        session.execute.return_value.first.return_value = None  # No existing active reservation
        link = _make_release_link()
        link.blacklisted_reason = None
        release = _make_release(links=[link])
        item = _make_media_item(media_type=kind, releases=[release])
        service = AutoDownloadService(session)
        monkeypatch.setattr(service, "load_media_item", AsyncMock(return_value=item))
        service._is_eligible = AsyncMock(return_value=True)
        service._resolve_scoring_params = AsyncMock(return_value={})
        service._get_best_link = AsyncMock(return_value=link)
        downloader = SimpleNamespace(guid=uuid.uuid4(), type="usenet_downloader")
        monkeypatch.setattr(
            "streamarr.modules.acquisition.services.auto_download.DownloaderService.get_all",
            AsyncMock(return_value=[downloader]),
        )
        scorer = AsyncMock(return_value=release)
        monkeypatch.setattr("streamarr.modules.acquisition.services.auto_download.MediaService.select_best_release", scorer)
        queue = AsyncMock()
        monkeypatch.setattr(getattr(worker,task), "kiq", queue)
        user = str(uuid.uuid4())
        await service.auto_download(str(item.guid), None, user)
        scorer.assert_awaited_once()
        session.commit.assert_awaited_once()
        queue.assert_awaited_once_with(str(link.guid), user)

    @pytest.mark.asyncio
    async def test_not_found(self):
        from streamarr.modules.acquisition.tasks import auto_download_media_item

        session = _mock_session()
        result_mock = MagicMock()
        result_mock.scalar_one_or_none.return_value = None
        session.execute = AsyncMock(return_value=result_mock)

        with patch("streamarr.modules.acquisition.tasks.sessionmanager") as sm:
            sm.session.return_value = _fake_session_ctx(session)
            await auto_download_media_item(str(uuid.uuid4()))

    @pytest.mark.asyncio
    async def test_already_has_file(self):
        from streamarr.modules.acquisition.tasks import auto_download_media_item

        session = _mock_session()

        media_item = _make_media_item(media_type=MediaType.MOVIES)
        existing_file = MagicMock(spec=MediaFile)

        call_count = 0
        async def mock_execute(stmt, *args, **kwargs):
            nonlocal call_count
            call_count += 1
            r = MagicMock()
            if call_count == 1:
                r.scalar_one_or_none.return_value = media_item
            elif call_count == 2:
                r.scalar_one_or_none.return_value = existing_file
            else:
                r.scalar_one_or_none.return_value = None
            return r

        session.execute = AsyncMock(side_effect=mock_execute)

        with patch("streamarr.modules.acquisition.tasks.sessionmanager") as sm:
            sm.session.return_value = _fake_session_ctx(session)
            await auto_download_media_item(str(media_item.guid))

    @pytest.mark.asyncio
    async def test_download_in_progress(self):
        from streamarr.modules.acquisition.tasks import auto_download_media_item

        session = _mock_session()

        media_item = _make_media_item(media_type=MediaType.MOVIES)
        existing_download = MagicMock()

        call_count = 0
        async def mock_execute(stmt, *args, **kwargs):
            nonlocal call_count
            call_count += 1
            r = MagicMock()
            if call_count == 1:
                r.scalar_one_or_none.return_value = media_item
            elif call_count == 2:
                r.scalar_one_or_none.return_value = None  # no file
            elif call_count == 3:
                r.scalar_one_or_none.return_value = existing_download  # download in progress
            else:
                r.scalar_one_or_none.return_value = None
            return r

        session.execute = AsyncMock(side_effect=mock_execute)

        with patch("streamarr.modules.acquisition.tasks.sessionmanager") as sm:
            sm.session.return_value = _fake_session_ctx(session)
            await auto_download_media_item(str(media_item.guid))

    @pytest.mark.asyncio
    async def test_no_releases(self):
        from streamarr.modules.acquisition.tasks import auto_download_media_item

        session = _mock_session()
        media_item = _make_media_item(media_type=MediaType.MOVIES)
        media_item.releases = []

        call_count = 0
        async def mock_execute(stmt, *args, **kwargs):
            nonlocal call_count
            call_count += 1
            r = MagicMock()
            if call_count == 1:
                r.scalar_one_or_none.return_value = media_item
            else:
                r.scalar_one_or_none.return_value = None
            return r

        session.execute = AsyncMock(side_effect=mock_execute)

        with patch("streamarr.modules.acquisition.tasks.sessionmanager") as sm:
            sm.session.return_value = _fake_session_ctx(session)
            await auto_download_media_item(str(media_item.guid))

    @pytest.mark.asyncio
    async def test_all_blacklisted(self):
        from streamarr.modules.acquisition.tasks import auto_download_media_item

        session = _mock_session()

        release = _make_release(blacklisted_reason="bad quality")
        media_item = _make_media_item(media_type=MediaType.MOVIES)
        media_item.releases = [release]

        call_count = 0
        async def mock_execute(stmt, *args, **kwargs):
            nonlocal call_count
            call_count += 1
            r = MagicMock()
            if call_count == 1:
                r.scalar_one_or_none.return_value = media_item
            else:
                r.scalar_one_or_none.return_value = None
            return r

        session.execute = AsyncMock(side_effect=mock_execute)

        with patch("streamarr.modules.acquisition.tasks.sessionmanager") as sm:
            sm.session.return_value = _fake_session_ctx(session)
            await auto_download_media_item(str(media_item.guid))

    @pytest.mark.asyncio
    async def test_no_best_release(self):
        from streamarr.modules.acquisition.tasks import auto_download_media_item

        session = _mock_session()

        release = _make_release()
        media_item = _make_media_item(media_type=MediaType.MOVIES)
        media_item.releases = [release]

        call_count = 0
        async def mock_execute(stmt, *args, **kwargs):
            nonlocal call_count
            call_count += 1
            r = MagicMock()
            if call_count == 1:
                r.scalar_one_or_none.return_value = media_item
            else:
                r.scalar_one_or_none.return_value = None
                r.scalars.return_value.all.return_value = []
            return r

        session.execute = AsyncMock(side_effect=mock_execute)

        mock_media_service = AsyncMock()
        mock_media_service.select_best_release = AsyncMock(return_value=None)

        mock_settings = AsyncMock()
        mock_settings.get = AsyncMock(return_value=[])

        with (
            patch("streamarr.modules.acquisition.tasks.sessionmanager") as sm,
            patch("streamarr.modules.acquisition.services.auto_download.MediaService", return_value=mock_media_service),
            patch("streamarr.modules.acquisition.services.auto_download.SettingsService", return_value=mock_settings),
        ):
            sm.session.return_value = _fake_session_ctx(session)
            await auto_download_media_item(str(media_item.guid))

    @pytest.mark.asyncio
    async def test_no_links_on_best_release(self):
        from streamarr.modules.acquisition.tasks import auto_download_media_item

        session = _mock_session()

        release = _make_release()
        media_item = _make_media_item(media_type=MediaType.MOVIES)
        media_item.releases = [release]

        call_count = 0
        async def mock_execute(stmt, *args, **kwargs):
            nonlocal call_count
            call_count += 1
            r = MagicMock()
            if call_count == 1:
                r.scalar_one_or_none.return_value = media_item
            elif call_count <= 3:
                r.scalar_one_or_none.return_value = None
            elif call_count == 4:
                # User lookup (no user_guid so this won't be reached, but just in case)
                r.scalar_one_or_none.return_value = None
            elif call_count == 5:
                # Release links - empty
                r.scalars.return_value.all.return_value = []
            else:
                r.scalar_one_or_none.return_value = None
                r.scalars.return_value.all.return_value = []
            return r

        session.execute = AsyncMock(side_effect=mock_execute)

        mock_media_service = AsyncMock()
        mock_media_service.select_best_release = AsyncMock(return_value=release)

        mock_settings = AsyncMock()
        mock_settings.get = AsyncMock(return_value=[])

        with (
            patch("streamarr.modules.acquisition.tasks.sessionmanager") as sm,
            patch("streamarr.modules.acquisition.services.auto_download.MediaService", return_value=mock_media_service),
            patch("streamarr.modules.acquisition.services.auto_download.SettingsService", return_value=mock_settings),
        ):
            sm.session.return_value = _fake_session_ctx(session)
            await auto_download_media_item(str(media_item.guid))

    @pytest.mark.asyncio
    async def test_no_downloaders(self):
        from streamarr.modules.acquisition.tasks import auto_download_media_item

        session = _mock_session()

        release_link = _make_release_link()
        release = _make_release(links=[release_link])
        media_item = _make_media_item(media_type=MediaType.MOVIES)
        media_item.releases = [release]

        call_count = 0
        async def mock_execute(stmt, *args, **kwargs):
            nonlocal call_count
            call_count += 1
            r = MagicMock()
            if call_count == 1:
                r.scalar_one_or_none.return_value = media_item
            elif call_count <= 3:
                r.scalar_one_or_none.return_value = None
            elif call_count == 4:
                # Release links
                r.scalars.return_value.all.return_value = [release_link]
            else:
                r.scalar_one_or_none.return_value = None
                r.scalars.return_value.all.return_value = []
            return r

        session.execute = AsyncMock(side_effect=mock_execute)

        mock_media_service = AsyncMock()
        mock_media_service.select_best_release = AsyncMock(return_value=release)

        mock_settings = AsyncMock()
        mock_settings.get = AsyncMock(return_value=[])

        with (
            patch("streamarr.modules.acquisition.tasks.sessionmanager") as sm,
            patch("streamarr.modules.acquisition.services.auto_download.MediaService", return_value=mock_media_service),
            patch("streamarr.modules.acquisition.services.auto_download.SettingsService", return_value=mock_settings),
            patch("streamarr.modules.acquisition.services.auto_download.DownloaderService") as dl_svc_cls,
        ):
            sm.session.return_value = _fake_session_ctx(session)
            dl_svc_cls.return_value.get_all = AsyncMock(return_value=[])
            await auto_download_media_item(str(media_item.guid))

    @pytest.mark.asyncio
    async def test_song_no_torrent_downloader(self):
        """A client for a different protocol cannot handle a music torrent."""
        from streamarr.modules.acquisition.tasks import auto_download_media_item

        session = _mock_session()

        release_link = _make_release_link(link_type="torrent")
        release = _make_release(links=[release_link])
        media_item = _make_media_item(media_type=MediaType.SONGS)
        media_item.releases = [release]

        call_count = 0
        async def mock_execute(stmt, *args, **kwargs):
            nonlocal call_count
            call_count += 1
            r = MagicMock()
            if call_count == 1:
                r.scalar_one_or_none.return_value = media_item
            elif call_count <= 3:
                r.scalar_one_or_none.return_value = None
            elif call_count == 4:
                r.scalars.return_value.all.return_value = [release_link]
            else:
                r.scalar_one_or_none.return_value = None
                r.scalars.return_value.all.return_value = []
            return r

        session.execute = AsyncMock(side_effect=mock_execute)

        # Only a Usenet client is available.
        downloader = MagicMock()
        downloader.guid = uuid.uuid4()
        downloader.type = "usenet_downloader"

        mock_media_service = AsyncMock()
        mock_media_service.select_best_release = AsyncMock(return_value=release)

        mock_settings = AsyncMock()
        mock_settings.get = AsyncMock(return_value=[])

        with (
            patch("streamarr.modules.acquisition.tasks.sessionmanager") as sm,
            patch("streamarr.modules.acquisition.services.auto_download.MediaService", return_value=mock_media_service),
            patch("streamarr.modules.acquisition.services.auto_download.SettingsService", return_value=mock_settings),
            patch("streamarr.modules.acquisition.services.auto_download.DownloaderService") as dl_svc_cls,
        ):
            sm.session.return_value = _fake_session_ctx(session)
            dl_svc_cls.return_value.get_all = AsyncMock(return_value=[downloader])
            await auto_download_media_item(str(media_item.guid))


# ---------------------------------------------------------------------------
# refresh_media_item_metadata
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("kind,provider", [
    (MediaType.MOVIES, "tmdb"), (MediaType.SHOWS, "tmdb"),
    (MediaType.GAMES, "igdb"), (MediaType.ARTISTS, None)
])
async def test_refresh_provider_selection(kind, provider, monkeypatch):
    from streamarr.modules.metadata import tasks as worker

    db = _mock_session()
    item = _make_media_item(media_type=kind)
    plugin = AsyncMock()
    refresh = AsyncMock()
    monkeypatch.setattr(worker, "sessionmanager", SimpleNamespace(session=lambda: _fake_session_ctx(db)))
    monkeypatch.setattr(worker, "get_tmdb_api_key", AsyncMock(return_value="key"))
    monkeypatch.setattr(worker, "TMDB", lambda **kwargs: plugin)
    monkeypatch.setattr(worker, "get_plugin_instance", lambda name: SimpleNamespace(metadata_plugin=plugin))
    monkeypatch.setattr("streamarr.modules.metadata.services.metadata_refresh.load_refresh_item", AsyncMock(return_value=item))
    monkeypatch.setattr("streamarr.modules.metadata.services.metadata_refresh.refresh_from_provider", refresh)
    await worker.refresh_media_item_metadata(str(item.guid))
    if provider:
        refresh.assert_awaited_once_with(db, item, plugin, provider)
        plugin.close.assert_awaited_once()
    else:
        refresh.assert_not_awaited()


class TestAddDownload:
    @pytest.mark.asyncio
    async def test_success(self):
        from streamarr.modules.downloads.tasks import add_download

        session = _mock_session()
        mock_dl_service = AsyncMock()
        mock_download = MagicMock()
        mock_download.title = "Movie"
        mock_dl_service.add_media_download = AsyncMock(return_value=mock_download)

        mock_dlr_service = AsyncMock()
        mock_dlr_service.get_all = AsyncMock(return_value=[MagicMock()])

        with (
            patch("streamarr.modules.downloads.tasks.sessionmanager") as sm,
            patch("streamarr.modules.downloads.tasks.DownloadService", return_value=mock_dl_service),
            patch("streamarr.modules.downloads.tasks.DownloaderService", return_value=mock_dlr_service),
        ):
            sm.session.return_value = _fake_session_ctx(session)
            await add_download("release-guid", str(uuid.uuid4()))

    @pytest.mark.asyncio
    async def test_failure(self):
        from streamarr.modules.downloads.tasks import add_download

        session = _mock_session()
        mock_dl_service = AsyncMock()
        mock_dl_service.add_media_download = AsyncMock(return_value=None)

        mock_dlr_service = AsyncMock()
        mock_dlr_service.get_all = AsyncMock(return_value=[])

        with (
            patch("streamarr.modules.downloads.tasks.sessionmanager") as sm,
            patch("streamarr.modules.downloads.tasks.DownloadService", return_value=mock_dl_service),
            patch("streamarr.modules.downloads.tasks.DownloaderService", return_value=mock_dlr_service),
        ):
            sm.session.return_value = _fake_session_ctx(session)
            await add_download("release-guid")


class TestAddShowDownload:
    @pytest.mark.asyncio
    async def test_success(self):
        from streamarr.modules.downloads.tasks import add_show_download

        session = _mock_session()
        mock_dl_service = AsyncMock()
        mock_download = MagicMock()
        mock_download.title = "Show Ep"
        mock_dl_service.add_media_download = AsyncMock(return_value=mock_download)

        mock_dlr_service = AsyncMock()
        mock_dlr_service.get_all = AsyncMock(return_value=[MagicMock()])

        with (
            patch("streamarr.modules.downloads.tasks.sessionmanager") as sm,
            patch("streamarr.modules.downloads.tasks.DownloadService", return_value=mock_dl_service),
            patch("streamarr.modules.downloads.tasks.DownloaderService", return_value=mock_dlr_service),
        ):
            sm.session.return_value = _fake_session_ctx(session)
            await add_show_download("release-guid", str(uuid.uuid4()))


class TestAddMusicDownload:
    @pytest.mark.asyncio
    async def test_success(self):
        from streamarr.modules.downloads.tasks import add_music_download

        session = _mock_session()
        mock_dl_service = AsyncMock()
        mock_download = MagicMock()
        mock_download.title = "Song"
        mock_dl_service.add_music_download = AsyncMock(return_value=mock_download)

        mock_dlr_service = AsyncMock()
        mock_dlr_service.get_all = AsyncMock(return_value=[MagicMock()])

        with (
            patch("streamarr.modules.downloads.tasks.sessionmanager") as sm,
            patch("streamarr.modules.downloads.tasks.DownloadService", return_value=mock_dl_service),
            patch("streamarr.modules.downloads.tasks.DownloaderService", return_value=mock_dlr_service),
        ):
            sm.session.return_value = _fake_session_ctx(session)
            await add_music_download("release-guid", str(uuid.uuid4()))


class TestHandleCompletedDownload:
    @pytest.mark.asyncio
    async def test_success(self):
        from streamarr.modules.downloads.tasks import handle_completed_download

        session = _mock_session()
        mock_dl_service = AsyncMock()
        mock_dl_service.handle_completed_download = AsyncMock(
            return_value={"success": True, "files_imported": 3}
        )

        with (
            patch("streamarr.modules.downloads.tasks.sessionmanager") as sm,
            patch("streamarr.modules.downloads.tasks.DownloadService", return_value=mock_dl_service),
        ):
            sm.session.return_value = _fake_session_ctx(session)
            await handle_completed_download("ext-123", "/path/to/file")

    @pytest.mark.asyncio
    async def test_failure_with_blacklist(self):
        from streamarr.modules.downloads.tasks import handle_completed_download

        session = _mock_session()
        mock_dl_service = AsyncMock()
        mock_dl_service.handle_completed_download = AsyncMock(
            return_value={
                "success": False,
                "error": "bad file",
                "blacklisted": True,
                "media_item_guid": str(uuid.uuid4()),
            }
        )
        mock_download = MagicMock()
        mock_download.user_guid = uuid.uuid4()
        mock_dl_service.get_by_external_id = AsyncMock(return_value=mock_download)

        with (
            patch("streamarr.modules.downloads.tasks.sessionmanager") as sm,
            patch("streamarr.modules.downloads.tasks.DownloadService", return_value=mock_dl_service),
            patch("streamarr.modules.acquisition.tasks.auto_download_media_item") as mock_auto_dl,
        ):
            sm.session.return_value = _fake_session_ctx(session)
            mock_auto_dl.kiq = AsyncMock()
            await handle_completed_download("ext-123", "/path/to/file")
            mock_auto_dl.kiq.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_exception(self):
        from streamarr.modules.downloads.tasks import handle_completed_download

        with patch("streamarr.modules.downloads.tasks.sessionmanager") as sm:
            session = _mock_session()
            sm.session.return_value = _fake_session_ctx(session)
            with (
                patch("streamarr.modules.downloads.tasks.DownloadService", side_effect=Exception("boom")),
            ):
                with pytest.raises(Exception, match="boom"):
                    await handle_completed_download("ext-123", "/path")


class TestProbeMediaFile:
    @pytest.mark.asyncio
    async def test_happy_path(self):
        from streamarr.modules.media.tasks import probe_media_file

        session = _mock_session()

        mock_file = MagicMock(spec=MediaFile)
        mock_file.file_path = "/media/movie.mkv"
        mock_file.height = None
        mock_file.width = None
        mock_file.codec = None
        mock_file.quality = None
        mock_file.duration = None
        mock_file.file_size = None
        mock_file.bitrate = None
        mock_file.probe_data = None

        session.get = AsyncMock(return_value=mock_file)

        probe_data = {
            "format": {"duration": "7200.5", "size": "5000000000", "bit_rate": "8000000"},
            "video_streams": [{"width": 1920, "height": 1080, "codec_name": "h264"}],
            "audio_streams": [{"codec_name": "aac"}],
            "subtitle_streams": [],
        }

        with (
            patch("streamarr.modules.media.tasks.sessionmanager") as sm,
            patch("streamarr.modules.playback.services.play.probe_video_full", return_value=probe_data),
        ):
            sm.session.return_value = _fake_session_ctx(session)
            result = await probe_media_file("some-guid")

            assert result["success"] is True

    @pytest.mark.asyncio
    async def test_file_not_found(self):
        from streamarr.modules.media.tasks import probe_media_file

        session = _mock_session()
        session.get = AsyncMock(return_value=None)

        with patch("streamarr.modules.media.tasks.sessionmanager") as sm:
            sm.session.return_value = _fake_session_ctx(session)
            result = await probe_media_file("missing-guid")
            assert result["success"] is False

    @pytest.mark.asyncio
    async def test_probe_failed(self):
        from streamarr.modules.media.tasks import probe_media_file

        session = _mock_session()
        mock_file = MagicMock(spec=MediaFile)
        mock_file.file_path = "/media/bad.mkv"
        session.get = AsyncMock(return_value=mock_file)

        with (
            patch("streamarr.modules.media.tasks.sessionmanager") as sm,
            patch("streamarr.modules.playback.services.play.probe_video_full", return_value=None),
        ):
            sm.session.return_value = _fake_session_ctx(session)
            result = await probe_media_file("some-guid")
            assert result["success"] is False


class TestSendNotificationEmail:
    @pytest.mark.asyncio
    async def test_success(self):
        from streamarr.modules.notifications.tasks import send_notification_email

        session = _mock_session()

        mock_notification = MagicMock()
        mock_notification.send_email = True
        mock_notification.subject = "Test"
        mock_notification.message = "Hello"
        mock_notification.user_id = uuid.uuid4()
        mock_notification.notification_type = MagicMock(value="info")

        mock_notif_service = AsyncMock()
        mock_notif_service.get_by_id = AsyncMock(return_value=mock_notification)
        mock_notif_service.mark_as_sent = AsyncMock()

        mock_user = MagicMock()
        mock_user.email = "test@example.com"

        session.get = AsyncMock(return_value=mock_user)

        with (
            patch("streamarr.modules.notifications.tasks.sessionmanager") as sm,
            patch("streamarr.modules.notifications.tasks.NotificationService", return_value=mock_notif_service),
            patch("streamarr.modules.notifications.tasks.email_service") as mock_email,
        ):
            sm.session.return_value = _fake_session_ctx(session)
            mock_email.send_notification_email = AsyncMock(return_value=True)
            await send_notification_email("notif-id")
            mock_notif_service.mark_as_sent.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_not_found(self):
        from streamarr.modules.notifications.tasks import send_notification_email

        session = _mock_session()
        mock_notif_service = AsyncMock()
        mock_notif_service.get_by_id = AsyncMock(return_value=None)

        with (
            patch("streamarr.modules.notifications.tasks.sessionmanager") as sm,
            patch("streamarr.modules.notifications.tasks.NotificationService", return_value=mock_notif_service),
        ):
            sm.session.return_value = _fake_session_ctx(session)
            await send_notification_email("notif-id")

    @pytest.mark.asyncio
    async def test_send_email_false(self):
        from streamarr.modules.notifications.tasks import send_notification_email

        session = _mock_session()
        mock_notification = MagicMock()
        mock_notification.send_email = False

        mock_notif_service = AsyncMock()
        mock_notif_service.get_by_id = AsyncMock(return_value=mock_notification)

        with (
            patch("streamarr.modules.notifications.tasks.sessionmanager") as sm,
            patch("streamarr.modules.notifications.tasks.NotificationService", return_value=mock_notif_service),
        ):
            sm.session.return_value = _fake_session_ctx(session)
            await send_notification_email("notif-id")

    @pytest.mark.asyncio
    async def test_user_not_found(self):
        from streamarr.modules.notifications.tasks import send_notification_email

        session = _mock_session()
        mock_notification = MagicMock()
        mock_notification.send_email = True
        mock_notification.user_id = uuid.uuid4()

        mock_notif_service = AsyncMock()
        mock_notif_service.get_by_id = AsyncMock(return_value=mock_notification)
        mock_notif_service.mark_as_sent = AsyncMock()

        session.get = AsyncMock(return_value=None)

        with (
            patch("streamarr.modules.notifications.tasks.sessionmanager") as sm,
            patch("streamarr.modules.notifications.tasks.NotificationService", return_value=mock_notif_service),
        ):
            sm.session.return_value = _fake_session_ctx(session)
            await send_notification_email("notif-id")
            mock_notif_service.mark_as_sent.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_email_send_failed(self):
        from streamarr.modules.notifications.tasks import send_notification_email

        session = _mock_session()
        mock_notification = MagicMock()
        mock_notification.send_email = True
        mock_notification.subject = "Test"
        mock_notification.message = "Hello"
        mock_notification.user_id = uuid.uuid4()
        mock_notification.notification_type = MagicMock(value="info")

        mock_notif_service = AsyncMock()
        mock_notif_service.get_by_id = AsyncMock(return_value=mock_notification)
        mock_notif_service.mark_as_sent = AsyncMock()

        mock_user = MagicMock()
        mock_user.email = "test@example.com"
        session.get = AsyncMock(return_value=mock_user)

        with (
            patch("streamarr.modules.notifications.tasks.sessionmanager") as sm,
            patch("streamarr.modules.notifications.tasks.NotificationService", return_value=mock_notif_service),
            patch("streamarr.modules.notifications.tasks.email_service") as mock_email,
        ):
            sm.session.return_value = _fake_session_ctx(session)
            mock_email.send_notification_email = AsyncMock(return_value=False)
            await send_notification_email("notif-id")


# ---------------------------------------------------------------------------
# Trending tasks
# ---------------------------------------------------------------------------


class TestTrendingTasks:
    @pytest.mark.asyncio
    async def test_import_trending_movies(self):
        from streamarr.modules.metadata.tasks import import_trending_movies

        session = _mock_session()
        mock_service = AsyncMock()
        mock_service.get_new_trending_movie_ids = AsyncMock(return_value=[1, 2])
        mock_service.update_trending_movies_list = AsyncMock()

        with (
            patch("streamarr.modules.metadata.tasks.sessionmanager") as sm,
            patch("streamarr.modules.metadata.tasks.TrendingService", return_value=mock_service),
            patch("streamarr.modules.metadata.tasks.import_movie") as mock_import,
            patch("streamarr.modules.metadata.tasks.asyncio.sleep", new_callable=AsyncMock),
        ):
            sm.session.return_value = _fake_session_ctx(session)
            mock_import.kiq = AsyncMock()
            await import_trending_movies()
            assert mock_import.kiq.await_count == 2

    @pytest.mark.asyncio
    async def test_import_trending_shows(self):
        from streamarr.modules.metadata.tasks import import_trending_shows

        session = _mock_session()
        mock_service = AsyncMock()
        mock_service.get_new_trending_show_ids = AsyncMock(return_value=[10])
        mock_service.update_trending_shows_list = AsyncMock()

        with (
            patch("streamarr.modules.metadata.tasks.sessionmanager") as sm,
            patch("streamarr.modules.metadata.tasks.TrendingService", return_value=mock_service),
            patch("streamarr.modules.metadata.tasks.import_show") as mock_import,
            patch("streamarr.modules.metadata.tasks.asyncio.sleep", new_callable=AsyncMock),
        ):
            sm.session.return_value = _fake_session_ctx(session)
            mock_import.kiq = AsyncMock()
            await import_trending_shows()

    @pytest.mark.asyncio
    async def test_import_trending_games(self):
        from streamarr.modules.metadata.tasks import import_trending_games

        session = _mock_session()
        mock_service = AsyncMock()
        mock_service.get_new_trending_game_ids = AsyncMock(return_value=[100])
        mock_service.update_trending_games_list = AsyncMock()

        with (
            patch("streamarr.modules.metadata.tasks.sessionmanager") as sm,
            patch("streamarr.modules.metadata.tasks.TrendingService", return_value=mock_service),
            patch("streamarr.modules.metadata.tasks.import_game") as mock_import,
            patch("streamarr.modules.metadata.tasks.asyncio.sleep", new_callable=AsyncMock),
        ):
            sm.session.return_value = _fake_session_ctx(session)
            mock_import.kiq = AsyncMock()
            await import_trending_games()


# ---------------------------------------------------------------------------
# Refresh downloader
# ---------------------------------------------------------------------------


class TestRefreshDownloader:
    @pytest.mark.asyncio
    async def test_happy_path_with_completed_and_failed(self):
        from streamarr.modules.downloads.tasks import refresh_downloader

        session = _mock_session()

        mock_downloader = MagicMock()
        mock_downloader.guid = uuid.uuid4()

        mock_dlr_service = AsyncMock()
        mock_dlr_service.get_model_by_id = AsyncMock(return_value=mock_downloader)

        mock_dl_service = AsyncMock()

        # Client mock
        mock_client = AsyncMock()
        completed_download = MagicMock()
        completed_download.status = "Completed"
        completed_download.external_id = "ext-1"

        failed_download = MagicMock()
        failed_download.status = "Failed"
        failed_download.external_id = "ext-2"
        failed_download.title = "Failed Item"
        failed_download.user_guid = uuid.uuid4()

        mock_dl_service.get_downloader_client = MagicMock(return_value=mock_client)

        mock_dl_service.retry_after_failure = AsyncMock(return_value=uuid.uuid4())

        mock_dl_service.update_downloads_from_client = AsyncMock(return_value=SimpleNamespace(
            updated=2, completed=[(completed_download, "/downloads/movie.mkv")], failed=[failed_download],
        ))
        with (
            patch("streamarr.modules.downloads.tasks.sessionmanager") as sm,
            patch("streamarr.modules.downloads.tasks.DownloaderService", return_value=mock_dlr_service),
            patch("streamarr.modules.downloads.tasks.DownloadService", return_value=mock_dl_service),
            patch("streamarr.modules.downloads.tasks.handle_completed_download") as mock_handle,
            patch("streamarr.modules.acquisition.tasks.auto_download_media_item") as mock_auto_dl,
        ):
            sm.session.return_value = _fake_session_ctx(session)
            mock_handle.kiq = AsyncMock()
            mock_auto_dl.kiq = AsyncMock()

            await refresh_downloader(str(mock_downloader.guid))

            mock_handle.kiq.assert_awaited_once_with(
                "ext-1", "/downloads/movie.mkv", None, str(completed_download.guid)
            )
            mock_client.get_downloads.assert_not_called()
            mock_client.close.assert_awaited_once()


# ---------------------------------------------------------------------------
# import_movie_metadata (search-based import)
# ---------------------------------------------------------------------------


class TestImportMovieMetadata:
    @pytest.mark.asyncio
    async def test_happy_path(self):
        from streamarr.modules.metadata.tasks import import_movie_metadata

        session = _mock_session()

        mock_tmdb = AsyncMock()
        mock_tmdb.search_movies = AsyncMock(
            return_value={"results": [{"id": 12345}]}
        )

        with (
            patch("streamarr.modules.metadata.tasks.sessionmanager") as sm,
            patch("streamarr.modules.metadata.tasks.get_tmdb_api_key", return_value="fake-key"),
            patch("streamarr.modules.metadata.tasks.TMDB", return_value=mock_tmdb),
            patch("streamarr.modules.metadata.tasks.import_movie") as mock_import,
        ):
            sm.session.return_value = _fake_session_ctx(session)
            mock_import.kiq = AsyncMock()

            await import_movie_metadata("Test Movie", 2024)

            mock_import.kiq.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_no_results(self):
        from streamarr.modules.metadata.tasks import import_movie_metadata

        session = _mock_session()

        mock_tmdb = AsyncMock()
        mock_tmdb.search_movies = AsyncMock(return_value={"results": []})

        with (
            patch("streamarr.modules.metadata.tasks.sessionmanager") as sm,
            patch("streamarr.modules.metadata.tasks.get_tmdb_api_key", return_value="fake-key"),
            patch("streamarr.modules.metadata.tasks.TMDB", return_value=mock_tmdb),
        ):
            sm.session.return_value = _fake_session_ctx(session)
            await import_movie_metadata("Unknown Movie", 2099)


# ---------------------------------------------------------------------------
# Cleanup tasks
# ---------------------------------------------------------------------------


class TestCleanupTasks:
    @pytest.mark.asyncio
    async def test_cleanup_orphaned_temp_files(self):
        from streamarr.modules.storage.tasks import cleanup_orphaned_temp_files

        session = _mock_session()
        mock_service = AsyncMock()
        mock_service.cleanup_transcode_temp = AsyncMock(
            return_value={"files_scanned": 10, "files_deleted": 2}
        )

        with (
            patch("streamarr.modules.storage.tasks.sessionmanager") as sm,
            patch(
                "streamarr.modules.storage.tasks.StorageCleanupService",
                return_value=mock_service,
            ),
        ):
            sm.session.return_value = _fake_session_ctx(session)
            result = await cleanup_orphaned_temp_files()
            assert result["files_deleted"] == 2

    @pytest.mark.asyncio
    async def test_cleanup_stale_sessions(self):
        from streamarr.modules.transcoding.tasks import cleanup_stale_transcoding_sessions

        mock_session_service = AsyncMock()
        mock_session_service.cleanup_stale_sessions = AsyncMock(return_value=3)

        with patch(
            "streamarr.modules.transcoding.services.transcoding_session.get_transcoding_session_service",
            return_value=mock_session_service,
        ):
            result = await cleanup_stale_transcoding_sessions()
            assert result["cleaned_sessions"] == 3

    @pytest.mark.asyncio
    async def test_cleanup_storage(self):
        from streamarr.modules.storage.tasks import cleanup_storage

        session = _mock_session()

        mock_settings = AsyncMock()
        mock_settings.get = AsyncMock(side_effect=lambda key, default=None: {
            "storage.temp_max_age_hours": 2.0,
            "storage.temp_max_size_gb": None,
            "storage.download_record_max_age_days": 30,
            "storage.cleanup_orphaned_files": True,
            "storage.cleanup_duplicates": True,
            "transcoding.temp_path": "/temp",
        }.get(key, default))

        mock_cleanup = AsyncMock()
        mock_cleanup.cleanup_transcode_temp = AsyncMock(
            return_value={"files_deleted": 5}
        )
        mock_cleanup.cleanup_old_downloads = AsyncMock(
            return_value={"records_deleted": 3}
        )
        mock_cleanup.cleanup_orphaned_media_files = AsyncMock(return_value={"removed": 1})
        mock_cleanup.cleanup_library_duplicates = AsyncMock(return_value={"removed": 0})
        mock_cleanup.get_storage_overview = AsyncMock(
            return_value={"temp": {"usage_percent": 45.2}}
        )

        with (
            patch("streamarr.modules.storage.jobs.cleanup.sessionmanager") as sm,
            patch("streamarr.modules.storage.jobs.cleanup.SettingsService", return_value=mock_settings),
            patch("streamarr.modules.storage.jobs.cleanup.StorageCleanupService", return_value=mock_cleanup),
        ):
            sm.session.return_value = _fake_session_ctx(session)
            result = await cleanup_storage()
            assert result["temp_cleanup"]["files_deleted"] == mock_cleanup.cleanup_transcode_temp.return_value["files_deleted"]
            mock_cleanup.cleanup_old_downloads.assert_awaited_once()


# ---------------------------------------------------------------------------
# Additional tests targeting uncovered lines
# ---------------------------------------------------------------------------


class TestRefreshDownloaderNoPath:
    """Cover lines 215-227: completed download with no path, job detail fallback."""

    @pytest.mark.asyncio
    async def test_completed_download_no_path_job_detail_fallback(self):
        """When completed download has no path, try get_job for path."""
        from streamarr.modules.downloads.tasks import refresh_downloader

        session = _mock_session()

        mock_downloader = MagicMock()
        mock_downloader.guid = uuid.uuid4()

        mock_dlr_service = AsyncMock()
        mock_dlr_service.get_model_by_id = AsyncMock(return_value=mock_downloader)

        mock_dl_service = AsyncMock()

        mock_client = AsyncMock()
        mock_client.get_job = AsyncMock(return_value={"path": "/downloads/movie.mkv"})
        mock_client._map_path = MagicMock(side_effect=lambda p: p)

        completed_download = MagicMock()
        completed_download.status = "Completed"
        completed_download.external_id = "ext-1"

        mock_dl_service.get_downloader_client = MagicMock(return_value=mock_client)

        mock_dl_service.update_downloads_from_client = AsyncMock(return_value=SimpleNamespace(
            updated=1, completed=[(completed_download, None)], failed=[],
        ))
        with (
            patch("streamarr.modules.downloads.tasks.sessionmanager") as sm,
            patch("streamarr.modules.downloads.tasks.DownloaderService", return_value=mock_dlr_service),
            patch("streamarr.modules.downloads.tasks.DownloadService", return_value=mock_dl_service),
            patch("streamarr.modules.downloads.tasks.handle_completed_download") as mock_handle,
        ):
            sm.session.return_value = _fake_session_ctx(session)
            mock_handle.kiq = AsyncMock()

            await refresh_downloader(str(mock_downloader.guid))
            mock_handle.kiq.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_completed_download_no_path_job_detail_exception(self):
        """Cover line 220-221: get_job raises exception (silently caught)."""
        from streamarr.modules.downloads.tasks import refresh_downloader

        session = _mock_session()

        mock_downloader = MagicMock()
        mock_downloader.guid = uuid.uuid4()

        mock_dlr_service = AsyncMock()
        mock_dlr_service.get_model_by_id = AsyncMock(return_value=mock_downloader)

        mock_dl_service = AsyncMock()

        mock_client = AsyncMock()
        mock_client.get_job = AsyncMock(side_effect=Exception("job detail error"))

        completed_download = MagicMock()
        completed_download.status = "Completed"
        completed_download.external_id = "ext-1"

        mock_dl_service.get_downloader_client = MagicMock(return_value=mock_client)

        mock_dl_service.update_downloads_from_client = AsyncMock(return_value=SimpleNamespace(
            updated=1, completed=[(completed_download, None)], failed=[],
        ))
        with (
            patch("streamarr.modules.downloads.tasks.sessionmanager") as sm,
            patch("streamarr.modules.downloads.tasks.DownloaderService", return_value=mock_dlr_service),
            patch("streamarr.modules.downloads.tasks.DownloadService", return_value=mock_dl_service),
            patch("streamarr.modules.downloads.tasks.handle_completed_download") as mock_handle,
        ):
            sm.session.return_value = _fake_session_ctx(session)
            mock_handle.kiq = AsyncMock()

            await refresh_downloader(str(mock_downloader.guid))
            # No path => skipped (line 223-227)
            mock_handle.kiq.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_failed_download_does_not_remove_history(self):
        """Retain the original job after a failed transfer."""
        from streamarr.modules.downloads.tasks import refresh_downloader

        session = _mock_session()

        mock_downloader = MagicMock()
        mock_downloader.guid = uuid.uuid4()

        mock_dlr_service = AsyncMock()
        mock_dlr_service.get_model_by_id = AsyncMock(return_value=mock_downloader)

        mock_dl_service = AsyncMock()

        mock_client = AsyncMock()

        failed_download = MagicMock()
        failed_download.status = "Failed"
        failed_download.external_id = "ext-2"
        failed_download.title = "Failed Item"
        failed_download.user_guid = None

        mock_dl_service.get_downloader_client = MagicMock(return_value=mock_client)
        mock_dl_service.retry_after_failure = AsyncMock(return_value=None)
        mock_dl_service.update_downloads_from_client = AsyncMock(return_value=SimpleNamespace(
            updated=1, completed=[], failed=[failed_download],
        ))
        with (
            patch("streamarr.modules.downloads.tasks.sessionmanager") as sm,
            patch("streamarr.modules.downloads.tasks.DownloaderService", return_value=mock_dlr_service),
            patch("streamarr.modules.downloads.tasks.DownloadService", return_value=mock_dl_service),
        ):
            sm.session.return_value = _fake_session_ctx(session)
            await refresh_downloader(str(mock_downloader.guid))
            mock_client.remove.assert_not_called()
            mock_dl_service.retry_after_failure.assert_awaited_once_with(failed_download)


class TestImportTrendingErrors:
    """Cover exception handlers for trending imports (lines 282-284, 452-454, 472-474)."""

    @pytest.mark.asyncio
    async def test_import_trending_movies_error(self):
        from streamarr.modules.metadata.tasks import import_trending_movies

        with patch("streamarr.modules.metadata.tasks.sessionmanager") as sm:
            session = _mock_session()
            sm.session.return_value = _fake_session_ctx(session)
            with patch("streamarr.modules.metadata.tasks.TrendingService", side_effect=Exception("trending fail")):
                with pytest.raises(Exception, match="trending fail"):
                    await import_trending_movies()

    @pytest.mark.asyncio
    async def test_import_trending_shows_error(self):
        from streamarr.modules.metadata.tasks import import_trending_shows

        with patch("streamarr.modules.metadata.tasks.sessionmanager") as sm:
            session = _mock_session()
            sm.session.return_value = _fake_session_ctx(session)
            with patch("streamarr.modules.metadata.tasks.TrendingService", side_effect=Exception("shows fail")):
                with pytest.raises(Exception, match="shows fail"):
                    await import_trending_shows()

    @pytest.mark.asyncio
    async def test_import_trending_games_error(self):
        from streamarr.modules.metadata.tasks import import_trending_games

        with patch("streamarr.modules.metadata.tasks.sessionmanager") as sm:
            session = _mock_session()
            sm.session.return_value = _fake_session_ctx(session)
            with patch("streamarr.modules.metadata.tasks.TrendingService", side_effect=Exception("games fail")):
                with pytest.raises(Exception, match="games fail"):
                    await import_trending_games()


class TestImportMovieMetadataErrors:
    """Cover lines 309-313: import_movie_metadata error + no tmdb_id."""

    @pytest.mark.asyncio
    async def test_no_tmdb_id_in_result(self):
        from streamarr.modules.metadata.tasks import import_movie_metadata

        session = _mock_session()
        mock_tmdb = AsyncMock()
        mock_tmdb.search_movies = AsyncMock(return_value={"results": [{"title": "No ID"}]})

        with (
            patch("streamarr.modules.metadata.tasks.sessionmanager") as sm,
            patch("streamarr.modules.metadata.tasks.get_tmdb_api_key", return_value="key"),
            patch("streamarr.modules.metadata.tasks.TMDB", return_value=mock_tmdb),
        ):
            sm.session.return_value = _fake_session_ctx(session)
            await import_movie_metadata("Test", 2024)

    @pytest.mark.asyncio
    async def test_exception(self):
        from streamarr.modules.metadata.tasks import import_movie_metadata

        with patch("streamarr.modules.metadata.tasks.sessionmanager") as sm:
            session = _mock_session()
            sm.session.return_value = _fake_session_ctx(session)
            with patch("streamarr.modules.metadata.tasks.get_tmdb_api_key", side_effect=Exception("key fail")):
                with pytest.raises(Exception, match="key fail"):
                    await import_movie_metadata("Test", 2024)


class TestSendNotificationEmailException:
    """Cover lines 1218-1222: exception handler in send_notification_email."""

    @pytest.mark.asyncio
    async def test_exception_marks_as_sent(self):
        from streamarr.modules.notifications.tasks import send_notification_email

        session = _mock_session()
        mock_notif_service = AsyncMock()
        mock_notif_service.get_by_id = AsyncMock(side_effect=Exception("notification fail"))
        mock_notif_service.mark_as_sent = AsyncMock()

        # Second session for exception handler
        session2 = _mock_session()
        mock_notif_service2 = AsyncMock()
        mock_notif_service2.mark_as_sent = AsyncMock()

        call_count = 0

        @asynccontextmanager
        async def fake_session_multi():
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                yield session
            else:
                yield session2

        with (
            patch("streamarr.modules.notifications.tasks.sessionmanager") as sm,
            patch("streamarr.modules.notifications.tasks.NotificationService") as notif_cls,
        ):
            sm.session = fake_session_multi
            notif_cls.side_effect = [mock_notif_service, mock_notif_service2]
            await send_notification_email("notif-id")
            mock_notif_service2.mark_as_sent.assert_awaited_once()


class TestProbeMediaFileQualityLevels:
    """Cover lines 1281, 1284-1289, 1309-1311: quality resolution branches + exception."""

    @pytest.mark.asyncio
    async def test_4k_quality(self):
        from streamarr.modules.media.tasks import probe_media_file

        session = _mock_session()
        mock_file = MagicMock(spec=MediaFile)
        mock_file.file_path = "/media/4k.mkv"
        mock_file.height = None
        mock_file.width = None
        mock_file.codec = None
        mock_file.quality = None
        mock_file.duration = None
        mock_file.file_size = None
        mock_file.bitrate = None
        mock_file.probe_data = None

        session.get = AsyncMock(return_value=mock_file)

        probe_data = {
            "format": {},
            "video_streams": [{"width": 3840, "height": 2160, "codec_name": "hevc"}],
            "audio_streams": [],
            "subtitle_streams": [],
        }

        with (
            patch("streamarr.modules.media.tasks.sessionmanager") as sm,
            patch("streamarr.modules.playback.services.play.probe_video_full", return_value=probe_data),
        ):
            sm.session.return_value = _fake_session_ctx(session)
            result = await probe_media_file("some-guid")
            assert result["success"] is True

    @pytest.mark.asyncio
    async def test_720p_quality(self):
        from streamarr.modules.media.tasks import probe_media_file

        session = _mock_session()
        mock_file = MagicMock(spec=MediaFile)
        mock_file.file_path = "/media/720p.mkv"
        mock_file.height = None
        mock_file.width = None
        mock_file.codec = None
        mock_file.quality = None
        mock_file.duration = None
        mock_file.file_size = None
        mock_file.bitrate = None
        mock_file.probe_data = None

        session.get = AsyncMock(return_value=mock_file)

        probe_data = {
            "format": {"duration": "3600", "size": "2000000000", "bit_rate": "4000000"},
            "video_streams": [{"width": 1280, "height": 720, "codec_name": "h264"}],
            "audio_streams": [],
            "subtitle_streams": [],
        }

        with (
            patch("streamarr.modules.media.tasks.sessionmanager") as sm,
            patch("streamarr.modules.playback.services.play.probe_video_full", return_value=probe_data),
        ):
            sm.session.return_value = _fake_session_ctx(session)
            result = await probe_media_file("some-guid")
            assert result["success"] is True

    @pytest.mark.asyncio
    async def test_480p_quality(self):
        from streamarr.modules.media.tasks import probe_media_file

        session = _mock_session()
        mock_file = MagicMock(spec=MediaFile)
        mock_file.file_path = "/media/480p.mkv"
        mock_file.height = None
        mock_file.width = None
        mock_file.codec = None
        mock_file.quality = None
        mock_file.duration = None
        mock_file.file_size = None
        mock_file.bitrate = None
        mock_file.probe_data = None

        session.get = AsyncMock(return_value=mock_file)

        probe_data = {
            "format": {},
            "video_streams": [{"width": 720, "height": 480, "codec_name": "mpeg4"}],
            "audio_streams": [],
            "subtitle_streams": [],
        }

        with (
            patch("streamarr.modules.media.tasks.sessionmanager") as sm,
            patch("streamarr.modules.playback.services.play.probe_video_full", return_value=probe_data),
        ):
            sm.session.return_value = _fake_session_ctx(session)
            result = await probe_media_file("some-guid")
            assert result["success"] is True

    @pytest.mark.asyncio
    async def test_sd_quality(self):
        from streamarr.modules.media.tasks import probe_media_file

        session = _mock_session()
        mock_file = MagicMock(spec=MediaFile)
        mock_file.file_path = "/media/sd.mkv"
        mock_file.height = None
        mock_file.width = None
        mock_file.codec = None
        mock_file.quality = None
        mock_file.duration = None
        mock_file.file_size = None
        mock_file.bitrate = None
        mock_file.probe_data = None

        session.get = AsyncMock(return_value=mock_file)

        probe_data = {
            "format": {},
            "video_streams": [{"width": 352, "height": 240, "codec_name": "mpeg2"}],
            "audio_streams": [],
            "subtitle_streams": [],
        }

        with (
            patch("streamarr.modules.media.tasks.sessionmanager") as sm,
            patch("streamarr.modules.playback.services.play.probe_video_full", return_value=probe_data),
        ):
            sm.session.return_value = _fake_session_ctx(session)
            result = await probe_media_file("some-guid")
            assert result["success"] is True

    @pytest.mark.asyncio
    async def test_probe_exception(self):
        """Cover lines 1309-1311: exception in probe_media_file."""
        from streamarr.modules.media.tasks import probe_media_file

        session = _mock_session()
        session.get = AsyncMock(side_effect=Exception("probe error"))

        with patch("streamarr.modules.media.tasks.sessionmanager") as sm:
            sm.session.return_value = _fake_session_ctx(session)
            result = await probe_media_file("some-guid")
            assert result["success"] is False
            assert "probe error" in result["error"]


class TestSearchReleasesEdgeCases:
    """Cover various edge cases in search_media_item_releases."""

    @pytest.mark.asyncio
    async def test_releases_without_links_re_search(self):
        """Cover line 1361: releases exist but none have links."""
        from streamarr.modules.acquisition.tasks import search_media_item_releases

        session = _mock_session()
        release_no_links = _make_release(title="No Links Release")
        release_no_links.links = []  # No links

        media_item = _make_media_item(
            title="Test Movie",
            media_type=MediaType.MOVIES,
            release_date=date(2024, 1, 1),
        )
        media_item.external_ids = [_make_ext_id("tmdb", "123")]
        media_item.releases = [release_no_links]

        result_mock = MagicMock()
        result_mock.scalar_one_or_none.return_value = media_item
        session.execute = AsyncMock(return_value=result_mock)

        mock_indexer_service = AsyncMock()
        mock_indexer_service.search_movies = AsyncMock(return_value=[])

        mock_redis_service = AsyncMock()

        with (
            patch("streamarr.modules.acquisition.tasks.sessionmanager") as sm,
            patch("streamarr.modules.acquisition.services.release_search.IndexerService", return_value=mock_indexer_service),
            patch(
                "streamarr.modules.acquisition.services.release_matcher.ReleaseMatcher.filter_matching_releases",
                return_value=[],
            ),
            patch("streamarr.modules.acquisition.services.release_search.get_plugin_instance", return_value=None),
            patch("streamarr.infrastructure.messaging.redis_event.get_redis_event_service", return_value=mock_redis_service),
        ):
            sm.session.return_value = _fake_session_ctx(session)
            await search_media_item_releases(str(media_item.guid))

    @pytest.mark.asyncio
    async def test_tvdb_id_from_ext_ids(self):
        """Cover line 1394: tvdb external ID extraction."""
        from streamarr.modules.acquisition.tasks import search_media_item_releases

        session = _mock_session()
        media_item = _make_media_item(
            title="Test Movie",
            media_type=MediaType.MOVIES,
            release_date=date(2024, 1, 1),
        )
        media_item.external_ids = [
            _make_ext_id("tmdb", "123"),
            _make_ext_id("tvdb", "456"),
        ]
        media_item.releases = []

        result_mock = MagicMock()
        result_mock.scalar_one_or_none.return_value = media_item
        session.execute = AsyncMock(return_value=result_mock)

        mock_indexer_service = AsyncMock()
        mock_indexer_service.search_movies = AsyncMock(return_value=[])

        mock_redis_service = AsyncMock()

        with (
            patch("streamarr.modules.acquisition.tasks.sessionmanager") as sm,
            patch("streamarr.modules.acquisition.services.release_search.IndexerService", return_value=mock_indexer_service),
            patch(
                "streamarr.modules.acquisition.services.release_matcher.ReleaseMatcher.filter_matching_releases",
                return_value=[],
            ),
            patch("streamarr.modules.acquisition.services.release_search.get_plugin_instance", return_value=None),
            patch("streamarr.infrastructure.messaging.redis_event.get_redis_event_service", return_value=mock_redis_service),
        ):
            sm.session.return_value = _fake_session_ctx(session)
            await search_media_item_releases(str(media_item.guid))

    @pytest.mark.asyncio
    async def test_episode_missing_season_number(self):
        """Cover lines 1489-1494, 1500-1504: episode with no season/episode numbers."""
        from streamarr.modules.acquisition.tasks import search_media_item_releases

        session = _mock_session()

        show_guid = uuid.uuid4()
        season_guid = uuid.uuid4()

        episode = _make_media_item(
            title="Episode",
            media_type=MediaType.EPISODES,
            parent_guid=season_guid,
            sequence_number=None,  # No episode number
        )
        episode.external_ids = [_make_ext_id("tmdb", "6001")]
        episode.releases = []

        # Season with no sequence_number and title without season info
        season = _make_media_item(
            guid=season_guid,
            title="Some Season",
            media_type=MediaType.SEASONS,
            parent_guid=show_guid,
            sequence_number=None,
        )
        season.external_ids = []

        show = _make_media_item(
            guid=show_guid,
            title="Test Show",
            media_type=MediaType.SHOWS,
            parent_guid=None,
        )
        show.external_ids = [_make_ext_id("tvdb", "99999")]

        _mock_episode_search(session, episode, season, show)

        with patch("streamarr.modules.acquisition.tasks.sessionmanager") as sm:
            sm.session.return_value = _fake_session_ctx(session)
            await search_media_item_releases(str(episode.guid))

    @pytest.mark.asyncio
    async def test_episode_season_number_from_title(self):
        """Cover lines 1489-1494: derive season number from title."""
        from streamarr.modules.acquisition.tasks import search_media_item_releases

        session = _mock_session()

        show_guid = uuid.uuid4()
        season_guid = uuid.uuid4()

        episode = _make_media_item(
            title="Pilot",
            media_type=MediaType.EPISODES,
            parent_guid=season_guid,
            sequence_number=1,
        )
        episode.external_ids = [_make_ext_id("tmdb", "6001")]
        episode.releases = []

        season = _make_media_item(
            guid=season_guid,
            title="Season 2",  # extractable season number
            media_type=MediaType.SEASONS,
            parent_guid=show_guid,
            sequence_number=None,  # No explicit sequence_number
        )
        season.external_ids = []

        show = _make_media_item(
            guid=show_guid,
            title="Test Show",
            media_type=MediaType.SHOWS,
            parent_guid=None,
            release_date=date(2020, 1, 1),
        )
        show.external_ids = [_make_ext_id("tvdb", "99999")]

        _mock_episode_search(session, episode, season, show)

        mock_indexer_service = AsyncMock()
        mock_indexer_service.search_shows = AsyncMock(return_value=[])

        mock_redis_service = AsyncMock()

        with (
            patch("streamarr.modules.acquisition.tasks.sessionmanager") as sm,
            patch("streamarr.modules.acquisition.services.release_search.IndexerService", return_value=mock_indexer_service),
            patch(
                "streamarr.modules.acquisition.services.release_matcher.ReleaseMatcher.filter_matching_releases",
                return_value=[],
            ),
            patch("streamarr.modules.acquisition.services.release_search.get_plugin_instance", return_value=None),
            patch("streamarr.infrastructure.messaging.redis_event.get_redis_event_service", return_value=mock_redis_service),
        ):
            sm.session.return_value = _fake_session_ctx(session)
            await search_media_item_releases(str(episode.guid))
            mock_indexer_service.search_shows.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_show_title_fallback(self):
        """Cover line 1508: show_title fallback when show has no title."""
        from streamarr.modules.acquisition.tasks import search_media_item_releases

        session = _mock_session()

        show_guid = uuid.uuid4()
        season_guid = uuid.uuid4()

        episode = _make_media_item(
            title="Episode Title",
            media_type=MediaType.EPISODES,
            parent_guid=season_guid,
            sequence_number=1,
        )
        episode.external_ids = [_make_ext_id("tmdb", "6001")]
        episode.releases = []

        season = _make_media_item(
            guid=season_guid,
            title="Season 1",
            media_type=MediaType.SEASONS,
            parent_guid=show_guid,
            sequence_number=1,
        )
        season.external_ids = []

        _mock_episode_search(session, episode, season, None)

        # No tvdb_id => line 1442 triggered
        mock_indexer_service = AsyncMock()
        mock_indexer_service.search_shows = AsyncMock(return_value=[])

        mock_redis_service = AsyncMock()

        with (
            patch("streamarr.modules.acquisition.tasks.sessionmanager") as sm,
            patch("streamarr.modules.acquisition.services.release_search.IndexerService", return_value=mock_indexer_service),
            patch(
                "streamarr.modules.acquisition.services.release_matcher.ReleaseMatcher.filter_matching_releases",
                return_value=[],
            ),
            patch("streamarr.modules.acquisition.services.release_search.get_plugin_instance", return_value=None),
            patch("streamarr.infrastructure.messaging.redis_event.get_redis_event_service", return_value=mock_redis_service),
        ):
            sm.session.return_value = _fake_session_ctx(session)
            await search_media_item_releases(str(episode.guid))

    @pytest.mark.asyncio
    async def test_song_uses_catalogue_names_with_an_optional_metadata_id(self):
        """An optional Spotify metadata ID must not replace the artist and song query."""
        from streamarr.modules.acquisition.tasks import search_media_item_releases

        session = _mock_session()

        song = _make_media_item(
            title="Test Song",
            media_type=MediaType.SONGS,
            description="Test Artist",
        )
        song.external_ids = [_make_ext_id("spotify", "spotify123")]
        song.releases = []

        result_mock = MagicMock()
        result_mock.scalar_one_or_none.return_value = song
        session.execute = AsyncMock(return_value=result_mock)

        mock_indexer_service = AsyncMock()
        mock_indexer_service.search_music_releases = AsyncMock(return_value=[])

        mock_redis_service = AsyncMock()

        with (
            patch("streamarr.modules.acquisition.tasks.sessionmanager") as sm,
            patch("streamarr.modules.acquisition.services.release_search.IndexerService", return_value=mock_indexer_service),
            patch("streamarr.modules.acquisition.services.release_search.get_plugin_instance", return_value=None),
            patch("streamarr.modules.acquisition.tasks.auto_download_media_item") as mock_auto_dl,
            patch("streamarr.infrastructure.messaging.redis_event.get_redis_event_service", return_value=mock_redis_service),
        ):
            sm.session.return_value = _fake_session_ctx(session)
            mock_auto_dl.kiq = AsyncMock()
            await search_media_item_releases(str(song.guid))
            mock_indexer_service.search_music_releases.assert_awaited_once()
            args = mock_indexer_service.search_music_releases.await_args.kwargs
            assert args["artist"] == "Test Artist"
            assert args["song"] == "Test Song"
            assert args["album"] is None

    @pytest.mark.asyncio
    async def test_release_string_link(self):
        """Cover lines 1699-1700: link_data is a string, not dict."""
        from streamarr.modules.acquisition.tasks import search_media_item_releases

        session = _mock_session()

        media_item = _make_media_item(
            title="Test Movie",
            media_type=MediaType.MOVIES,
            release_date=date(2024, 1, 1),
        )
        media_item.external_ids = [_make_ext_id("tmdb", "123")]
        media_item.releases = []

        result_mock = MagicMock()
        result_mock.scalar_one_or_none.return_value = media_item
        session.execute = AsyncMock(return_value=result_mock)

        mock_indexer_service = AsyncMock()
        releases_data = [
            {
                "title": "Movie.2024.720p",
                "size": 1000,
                "links": ["http://example.com/nzb1"],  # string link, not dict
                "indexer_guid": str(uuid.uuid4()),
                "publish_date": None,
            },
        ]
        mock_indexer_service.search_movies = AsyncMock(return_value=releases_data)

        mock_matcher_result = SimpleNamespace(match_type="title_year", score=0.9)
        mock_plugin = AsyncMock()
        mock_plugin.extract_release_metadata = AsyncMock(return_value={})

        mock_redis_service = AsyncMock()

        with (
            patch("streamarr.modules.acquisition.tasks.sessionmanager") as sm,
            patch("streamarr.modules.acquisition.services.release_search.IndexerService", return_value=mock_indexer_service),
            patch(
                "streamarr.modules.acquisition.services.release_matcher.ReleaseMatcher.filter_matching_releases",
                return_value=[(releases_data[0], mock_matcher_result)],
            ),
            patch("streamarr.modules.acquisition.services.release_search.get_plugin_instance", return_value=mock_plugin),
            patch("streamarr.modules.acquisition.tasks.auto_download_media_item") as mock_auto_dl,
            patch("streamarr.infrastructure.messaging.redis_event.get_redis_event_service", return_value=mock_redis_service),
        ):
            sm.session.return_value = _fake_session_ctx(session)
            mock_auto_dl.kiq = AsyncMock()
            await search_media_item_releases(str(media_item.guid))

    @pytest.mark.asyncio
    async def test_extract_metadata_exception(self):
        """Cover lines 1623-1624: extract_release_metadata raises exception."""
        from streamarr.modules.acquisition.tasks import search_media_item_releases

        session = _mock_session()

        media_item = _make_media_item(
            title="Test Movie",
            media_type=MediaType.MOVIES,
            release_date=date(2024, 1, 1),
        )
        media_item.external_ids = [_make_ext_id("tmdb", "123")]
        media_item.releases = []

        result_mock = MagicMock()
        result_mock.scalar_one_or_none.return_value = media_item
        session.execute = AsyncMock(return_value=result_mock)

        mock_indexer_service = AsyncMock()
        releases_data = [
            {
                "title": "Movie.2024.720p",
                "size": 1000,
                "link": "http://example.com/nzb1",
                "indexer_guid": str(uuid.uuid4()),
                "publish_date": None,
            },
        ]
        mock_indexer_service.search_movies = AsyncMock(return_value=releases_data)

        mock_matcher_result = SimpleNamespace(match_type="title_year", score=0.9)
        mock_plugin = AsyncMock()
        mock_plugin.extract_release_metadata = AsyncMock(side_effect=Exception("parse error"))

        mock_redis_service = AsyncMock()

        with (
            patch("streamarr.modules.acquisition.tasks.sessionmanager") as sm,
            patch("streamarr.modules.acquisition.services.release_search.IndexerService", return_value=mock_indexer_service),
            patch(
                "streamarr.modules.acquisition.services.release_matcher.ReleaseMatcher.filter_matching_releases",
                return_value=[(releases_data[0], mock_matcher_result)],
            ),
            patch("streamarr.modules.acquisition.services.release_search.get_plugin_instance", return_value=mock_plugin),
            patch("streamarr.modules.acquisition.tasks.auto_download_media_item") as mock_auto_dl,
            patch("streamarr.infrastructure.messaging.redis_event.get_redis_event_service", return_value=mock_redis_service),
        ):
            sm.session.return_value = _fake_session_ctx(session)
            mock_auto_dl.kiq = AsyncMock()
            await search_media_item_releases(str(media_item.guid))

    @pytest.mark.asyncio
    async def test_duplicate_release_title(self):
        """Cover line 1609: skip duplicate release title."""
        from streamarr.modules.acquisition.tasks import search_media_item_releases

        session = _mock_session()

        existing_release = _make_release(title="Existing.Release.720p")
        existing_release.links = []  # No links so re-search happens

        media_item = _make_media_item(
            title="Test Movie",
            media_type=MediaType.MOVIES,
            release_date=date(2024, 1, 1),
        )
        media_item.external_ids = [_make_ext_id("tmdb", "123")]
        media_item.releases = [existing_release]

        result_mock = MagicMock()
        result_mock.scalar_one_or_none.return_value = media_item
        session.execute = AsyncMock(return_value=result_mock)

        mock_indexer_service = AsyncMock()
        releases_data = [
            {
                "title": "Existing.Release.720p",  # Duplicate
                "size": 1000,
                "link": "http://example.com/nzb",
                "indexer_guid": str(uuid.uuid4()),
                "publish_date": None,
            },
        ]
        mock_indexer_service.search_movies = AsyncMock(return_value=releases_data)

        mock_matcher_result = SimpleNamespace(match_type="title_year", score=0.9)

        mock_redis_service = AsyncMock()

        with (
            patch("streamarr.modules.acquisition.tasks.sessionmanager") as sm,
            patch("streamarr.modules.acquisition.services.release_search.IndexerService", return_value=mock_indexer_service),
            patch(
                "streamarr.modules.acquisition.services.release_matcher.ReleaseMatcher.filter_matching_releases",
                return_value=[(releases_data[0], mock_matcher_result)],
            ),
            patch("streamarr.modules.acquisition.services.release_search.get_plugin_instance", return_value=None),
            patch("streamarr.infrastructure.messaging.redis_event.get_redis_event_service", return_value=mock_redis_service),
        ):
            sm.session.return_value = _fake_session_ctx(session)
            await search_media_item_releases(str(media_item.guid))

    @pytest.mark.asyncio
    async def test_show_year_from_parent(self):
        """Cover line 1555-1556: media_year from show.release_date."""
        from streamarr.modules.acquisition.tasks import search_media_item_releases

        session = _mock_session()

        show_guid = uuid.uuid4()
        season_guid = uuid.uuid4()

        episode = _make_media_item(
            title="Episode 1",
            media_type=MediaType.EPISODES,
            parent_guid=season_guid,
            sequence_number=1,
            release_date=None,  # No release_date
        )
        episode.external_ids = [_make_ext_id("tmdb", "6001")]
        episode.releases = []

        season = _make_media_item(
            guid=season_guid,
            title="Season 1",
            media_type=MediaType.SEASONS,
            parent_guid=show_guid,
            sequence_number=1,
        )
        season.external_ids = []

        show = _make_media_item(
            guid=show_guid,
            title="Test Show",
            media_type=MediaType.SHOWS,
            parent_guid=None,
            release_date=date(2020, 6, 15),  # Has release_date
        )
        show.external_ids = [_make_ext_id("tvdb", "99999")]

        _mock_episode_search(session, episode, season, show)

        mock_indexer_service = AsyncMock()
        mock_indexer_service.search_shows = AsyncMock(return_value=[])

        mock_redis_service = AsyncMock()

        with (
            patch("streamarr.modules.acquisition.tasks.sessionmanager") as sm,
            patch("streamarr.modules.acquisition.services.release_search.IndexerService", return_value=mock_indexer_service),
            patch(
                "streamarr.modules.acquisition.services.release_matcher.ReleaseMatcher.filter_matching_releases",
                return_value=[],
            ),
            patch("streamarr.modules.acquisition.services.release_search.get_plugin_instance", return_value=None),
            patch("streamarr.infrastructure.messaging.redis_event.get_redis_event_service", return_value=mock_redis_service),
        ):
            sm.session.return_value = _fake_session_ctx(session)
            await search_media_item_releases(str(episode.guid))

    @pytest.mark.asyncio
    async def test_websocket_publish_exception(self):
        """Cover lines 1747-1748: WebSocket publish exception is caught."""
        from streamarr.modules.acquisition.tasks import search_media_item_releases

        session = _mock_session()

        media_item = _make_media_item(
            title="Test Movie",
            media_type=MediaType.MOVIES,
            release_date=date(2024, 1, 1),
        )
        media_item.external_ids = [_make_ext_id("tmdb", "123")]
        media_item.releases = []

        result_mock = MagicMock()
        result_mock.scalar_one_or_none.return_value = media_item
        session.execute = AsyncMock(return_value=result_mock)

        mock_indexer_service = AsyncMock()
        releases_data = [
            {
                "title": "Movie.2024.720p",
                "size": 1000,
                "link": "http://example.com/nzb",
                "indexer_guid": str(uuid.uuid4()),
                "publish_date": None,
            },
        ]
        mock_indexer_service.search_movies = AsyncMock(return_value=releases_data)

        mock_matcher_result = SimpleNamespace(match_type="title_year", score=0.9)
        mock_plugin = AsyncMock()
        mock_plugin.extract_release_metadata = AsyncMock(return_value={})

        # Redis service that raises on publish
        mock_redis_service = AsyncMock()
        mock_redis_service.publish_media_item_updated = AsyncMock(
            side_effect=Exception("redis publish fail")
        )

        with (
            patch("streamarr.modules.acquisition.tasks.sessionmanager") as sm,
            patch("streamarr.modules.acquisition.services.release_search.IndexerService", return_value=mock_indexer_service),
            patch(
                "streamarr.modules.acquisition.services.release_matcher.ReleaseMatcher.filter_matching_releases",
                return_value=[(releases_data[0], mock_matcher_result)],
            ),
            patch("streamarr.modules.acquisition.services.release_search.get_plugin_instance", return_value=mock_plugin),
            patch("streamarr.modules.acquisition.tasks.auto_download_media_item") as mock_auto_dl,
            patch("streamarr.infrastructure.messaging.redis_event.get_redis_event_service", return_value=mock_redis_service),
        ):
            sm.session.return_value = _fake_session_ctx(session)
            mock_auto_dl.kiq = AsyncMock()

            # Should not raise despite redis publish failure
            await search_media_item_releases(str(media_item.guid))
            # Auto-download is no longer triggered by search
            mock_auto_dl.kiq.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_search_exception(self):
        """Cover lines 1750-1752: search_media_item_releases exception."""
        from streamarr.modules.acquisition.tasks import search_media_item_releases

        with patch("streamarr.modules.acquisition.tasks.sessionmanager") as sm:
            session = _mock_session()
            sm.session.return_value = _fake_session_ctx(session)
            session.execute = AsyncMock(side_effect=Exception("search fail"))
            with pytest.raises(Exception, match="search fail"):
                await search_media_item_releases(str(uuid.uuid4()))


class TestAutoDownloadEdgeCases:
    """Cover auto_download_media_item edge cases."""

    @pytest.mark.asyncio
    async def test_user_language_exception(self):
        """Cover lines 1868-1869: user language fetch exception."""
        from streamarr.modules.acquisition.tasks import auto_download_media_item

        session = _mock_session()

        release_link = _make_release_link()
        release = _make_release(title="Best.Movie.1080p", links=[release_link])

        media_item = _make_media_item(
            title="Test Movie",
            media_type=MediaType.MOVIES,
        )
        media_item.releases = [release]

        call_count = 0
        async def mock_execute(stmt, *args, **kwargs):
            nonlocal call_count
            call_count += 1
            r = MagicMock()
            if call_count == 1:
                r.scalar_one_or_none.return_value = media_item
            elif call_count == 2:
                r.scalar_one_or_none.return_value = None
            elif call_count == 3:
                r.scalar_one_or_none.return_value = None
            elif call_count == 4:
                # User lookup raises exception
                raise Exception("user lookup fail")
            elif call_count == 5:
                r.scalars.return_value.all.return_value = [release_link]
            else:
                r.scalar_one_or_none.return_value = None
                r.scalars.return_value.all.return_value = []
            return r

        session.execute = AsyncMock(side_effect=mock_execute)

        mock_downloader = MagicMock()
        mock_downloader.guid = uuid.uuid4()
        mock_downloader.type = "usenet_downloader"

        mock_media_service = AsyncMock()
        mock_media_service.select_best_release = AsyncMock(return_value=release)

        mock_settings = AsyncMock()
        mock_settings.get = AsyncMock(return_value=[])

        with (
            patch("streamarr.modules.acquisition.tasks.sessionmanager") as sm,
            patch("streamarr.modules.acquisition.services.auto_download.MediaService", return_value=mock_media_service),
            patch("streamarr.modules.acquisition.services.auto_download.SettingsService", return_value=mock_settings),
            patch("streamarr.modules.acquisition.services.auto_download.DownloaderService") as dl_svc_cls,
            patch("streamarr.modules.downloads.tasks.add_download") as mock_add_dl,
        ):
            sm.session.return_value = _fake_session_ctx(session)
            dl_svc_cls.return_value.get_all = AsyncMock(return_value=[mock_downloader])
            mock_add_dl.kiq = AsyncMock()

            user_guid = str(uuid.uuid4())
            await auto_download_media_item(str(media_item.guid), None, user_guid)

    @pytest.mark.asyncio
    async def test_allowed_languages_exception(self):
        """Cover lines 1885-1886: allowed_languages fetch exception."""
        from streamarr.modules.acquisition.tasks import auto_download_media_item

        session = _mock_session()

        release_link = _make_release_link()
        release = _make_release(title="Movie.1080p", links=[release_link])

        media_item = _make_media_item(
            title="Test Movie",
            media_type=MediaType.MOVIES,
        )
        media_item.releases = [release]

        call_count = 0
        async def mock_execute(stmt, *args, **kwargs):
            nonlocal call_count
            call_count += 1
            r = MagicMock()
            if call_count == 1:
                r.scalar_one_or_none.return_value = media_item
            elif call_count <= 3:
                r.scalar_one_or_none.return_value = None
            elif call_count == 4:
                r.scalars.return_value.all.return_value = [release_link]
            else:
                r.scalar_one_or_none.return_value = None
                r.scalars.return_value.all.return_value = []
            return r

        session.execute = AsyncMock(side_effect=mock_execute)

        mock_downloader = MagicMock()
        mock_downloader.guid = uuid.uuid4()
        mock_downloader.type = "usenet_downloader"

        mock_media_service = AsyncMock()
        mock_media_service.select_best_release = AsyncMock(return_value=release)

        # SettingsService.get raises on first call (allowed_languages)
        mock_settings = AsyncMock()
        mock_settings.get = AsyncMock(side_effect=Exception("settings fail"))

        with (
            patch("streamarr.modules.acquisition.tasks.sessionmanager") as sm,
            patch("streamarr.modules.acquisition.services.auto_download.MediaService", return_value=mock_media_service),
            patch("streamarr.modules.acquisition.services.auto_download.SettingsService", return_value=mock_settings),
            patch("streamarr.modules.acquisition.services.auto_download.DownloaderService") as dl_svc_cls,
            patch("streamarr.modules.downloads.tasks.add_download") as mock_add_dl,
        ):
            sm.session.return_value = _fake_session_ctx(session)
            dl_svc_cls.return_value.get_all = AsyncMock(return_value=[mock_downloader])
            mock_add_dl.kiq = AsyncMock()

            await auto_download_media_item(str(media_item.guid))

    @pytest.mark.asyncio
    async def test_no_links_on_release(self):
        """Cover lines 1928-1932: best release has no links."""
        from streamarr.modules.acquisition.tasks import auto_download_media_item

        session = _mock_session()

        release = _make_release(title="Movie.1080p")
        media_item = _make_media_item(media_type=MediaType.MOVIES)
        media_item.releases = [release]

        call_count = 0
        async def mock_execute(stmt, *args, **kwargs):
            nonlocal call_count
            call_count += 1
            r = MagicMock()
            if call_count == 1:
                r.scalar_one_or_none.return_value = media_item
            elif call_count <= 3:
                r.scalar_one_or_none.return_value = None
            elif call_count == 4:
                r.scalars.return_value.all.return_value = []  # No links
            else:
                r.scalar_one_or_none.return_value = None
                r.scalars.return_value.all.return_value = []
            return r

        session.execute = AsyncMock(side_effect=mock_execute)

        mock_media_service = AsyncMock()
        mock_media_service.select_best_release = AsyncMock(return_value=release)

        mock_settings = AsyncMock()
        mock_settings.get = AsyncMock(return_value=[])

        with (
            patch("streamarr.modules.acquisition.tasks.sessionmanager") as sm,
            patch("streamarr.modules.acquisition.services.auto_download.MediaService", return_value=mock_media_service),
            patch("streamarr.modules.acquisition.services.auto_download.SettingsService", return_value=mock_settings),
        ):
            sm.session.return_value = _fake_session_ctx(session)
            await auto_download_media_item(str(media_item.guid))

    @pytest.mark.asyncio
    async def test_exception(self):
        """Cover lines 1982-1984: auto_download_media_item exception."""
        from streamarr.modules.acquisition.tasks import auto_download_media_item

        with patch("streamarr.modules.acquisition.tasks.sessionmanager") as sm:
            session = _mock_session()
            sm.session.return_value = _fake_session_ctx(session)
            session.execute = AsyncMock(side_effect=Exception("auto dl fail"))
            with pytest.raises(Exception, match="auto dl fail"):
                await auto_download_media_item(str(uuid.uuid4()))


class TestCleanupExceptions:
    """Cover exception handlers for cleanup tasks."""

    @pytest.mark.asyncio
    async def test_cleanup_orphaned_temp_exception(self):
        """Cover lines 2413-2415."""
        from streamarr.modules.storage.tasks import cleanup_orphaned_temp_files

        with patch("streamarr.modules.storage.tasks.sessionmanager") as sm:
            session = _mock_session()
            sm.session.return_value = _fake_session_ctx(session)
            with patch(
                "streamarr.modules.storage.tasks.StorageCleanupService",
                side_effect=Exception("cleanup fail"),
            ):
                with pytest.raises(Exception, match="cleanup fail"):
                    await cleanup_orphaned_temp_files()

    @pytest.mark.asyncio
    async def test_cleanup_stale_sessions_exception(self):
        """Cover lines 2440-2442."""
        from streamarr.modules.transcoding.tasks import cleanup_stale_transcoding_sessions

        with patch(
            "streamarr.modules.transcoding.services.transcoding_session.get_transcoding_session_service",
            side_effect=Exception("session fail"),
        ):
            with pytest.raises(Exception, match="session fail"):
                await cleanup_stale_transcoding_sessions()


def _session_service():
    from streamarr.modules.transcoding.services.transcoding_session import TranscodingSessionService

    service = AsyncMock()
    service.recover_crashed_session = TranscodingSessionService.recover_crashed_session.__get__(service)
    return service


class TestMonitorActiveTranscodes:
    """Cover lines 2458-2608: monitor_active_transcodes function."""

    @pytest.mark.asyncio
    async def test_no_sessions(self):
        """Empty sessions should return zeros."""
        from streamarr.modules.transcoding.tasks import monitor_active_transcodes

        mock_session_service = _session_service()
        mock_session_service.get_all_sessions = AsyncMock(return_value=[])

        with patch(
            "streamarr.modules.transcoding.jobs.playback.get_transcoding_session_service",
            return_value=mock_session_service,
        ):
            result = await monitor_active_transcodes()
            assert result == {"checked": 0, "restarted": 0, "failed": 0}

    @pytest.mark.asyncio
    async def test_running_session_skipped(self):
        """A session whose container is still running should be skipped."""
        from streamarr.modules.transcoding.tasks import monitor_active_transcodes

        mock_session = MagicMock(last_retry_at=None)
        mock_session.session_id = "sess-1"
        mock_session.status = "active"
        mock_session.retry_count = 0
        mock_session.user_guid = None

        mock_session_service = _session_service()
        mock_session_service.get_all_sessions = AsyncMock(return_value=[mock_session])

        mock_computing_service = AsyncMock()
        mock_computing_service.list_tasks = AsyncMock(
            return_value=[{"task_id": mock_session.container_id, "status": "running"}]
        )

        db_session = _mock_session()

        @asynccontextmanager
        async def mock_computing_ctx(db):
            yield mock_computing_service

        with (
            patch(
                "streamarr.modules.transcoding.jobs.playback.get_transcoding_session_service",
                return_value=mock_session_service,
            ),
            patch("streamarr.modules.transcoding.jobs.playback.sessionmanager") as sm,
            patch("streamarr.modules.transcoding.jobs.playback.ComputingService", side_effect=mock_computing_ctx),
        ):
            sm.session.return_value = _fake_session_ctx(db_session)
            result = await monitor_active_transcodes()
            assert result["checked"] == 1
            assert result["restarted"] == 0

    @pytest.mark.asyncio
    async def test_failed_session_skipped(self):
        """A session already marked as failed should be skipped."""
        from streamarr.modules.transcoding.tasks import monitor_active_transcodes

        mock_session = MagicMock(last_retry_at=None)
        mock_session.session_id = "sess-1"
        mock_session.status = "failed"

        mock_session_service = _session_service()
        mock_session_service.get_all_sessions = AsyncMock(return_value=[mock_session])

        mock_computing_service = AsyncMock()

        db_session = _mock_session()

        @asynccontextmanager
        async def mock_computing_ctx(db):
            yield mock_computing_service

        with (
            patch(
                "streamarr.modules.transcoding.jobs.playback.get_transcoding_session_service",
                return_value=mock_session_service,
            ),
            patch("streamarr.modules.transcoding.jobs.playback.sessionmanager") as sm,
            patch("streamarr.modules.transcoding.jobs.playback.ComputingService", side_effect=mock_computing_ctx),
        ):
            sm.session.return_value = _fake_session_ctx(db_session)
            result = await monitor_active_transcodes()
            assert result["checked"] == 0

    @pytest.mark.asyncio
    async def test_retries_exhausted_marks_failed(self):
        """Cover session with retries exhausted: mark failed + notify user."""
        from streamarr.modules.transcoding.tasks import monitor_active_transcodes

        mock_session = MagicMock(last_retry_at=None)
        mock_session.session_id = "sess-1"
        mock_session.status = "active"
        mock_session.retry_count = 2  # >= MAX_TRANSCODE_RETRIES
        mock_session.user_guid = str(uuid.uuid4())
        mock_session.content_id = "content-1"
        mock_session.content_title = "Test Movie"

        mock_session_service = _session_service()
        mock_session_service.get_all_sessions = AsyncMock(return_value=[mock_session])
        mock_session_service.increment_retry = AsyncMock(return_value=2)
        mock_session_service.mark_failed = AsyncMock()

        mock_computing_service = AsyncMock()
        mock_computing_service.list_tasks = AsyncMock(
            return_value=[{"task_id": mock_session.container_id, "status": "stopped"}]
        )

        mock_redis_service = AsyncMock()

        db_session = _mock_session()

        @asynccontextmanager
        async def mock_computing_ctx(db):
            yield mock_computing_service

        with (
            patch(
                "streamarr.modules.transcoding.jobs.playback.get_transcoding_session_service",
                return_value=mock_session_service,
            ),
            patch("streamarr.modules.transcoding.jobs.playback.sessionmanager") as sm,
            patch("streamarr.modules.transcoding.jobs.playback.ComputingService", side_effect=mock_computing_ctx),
            patch("streamarr.modules.transcoding.jobs.playback.get_redis_event_service", return_value=mock_redis_service),
        ):
            sm.session.return_value = _fake_session_ctx(db_session)
            result = await monitor_active_transcodes()
            assert result["failed"] == 1
            mock_session_service.mark_failed.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_restart_success(self):
        """Cover successful restart of crashed transcode."""
        from streamarr.modules.transcoding.tasks import monitor_active_transcodes

        mock_session = MagicMock(last_retry_at=None)
        mock_session.session_id = "sess-1"
        mock_session.status = "active"
        mock_session.retry_count = 0
        mock_session.user_guid = str(uuid.uuid4())
        mock_session.input_path = "/media/movie.mkv"
        mock_session.video_codec = "h264"
        mock_session.audio_codec = "aac"
        mock_session.video_bitrate = "5000k"
        mock_session.audio_bitrate = "192k"
        mock_session.start_position = 0
        mock_session.resolution = "1920x1080"
        mock_session.user_name = "test_user"
        mock_session.content_type = "movie"
        mock_session.content_id = "content-1"
        mock_session.content_title = "Test Movie"

        mock_session_service = _session_service()
        mock_session_service.get_all_sessions = AsyncMock(return_value=[mock_session])
        mock_session_service.increment_retry = AsyncMock(return_value=1)
        mock_session_service.mark_active = AsyncMock()

        mock_computing_service = AsyncMock()
        mock_computing_service.list_tasks = AsyncMock(
            return_value=[{"task_id": mock_session.container_id, "status": "stopped"}]
        )

        mock_redis_service = AsyncMock()
        db_session = _mock_session()

        @asynccontextmanager
        async def mock_computing_ctx(db):
            yield mock_computing_service

        with (
            patch(
                "streamarr.modules.transcoding.jobs.playback.get_transcoding_session_service",
                return_value=mock_session_service,
            ),
            patch("streamarr.modules.transcoding.jobs.playback.sessionmanager") as sm,
            patch("streamarr.modules.transcoding.jobs.playback.ComputingService", side_effect=mock_computing_ctx),
            patch("streamarr.modules.transcoding.jobs.playback.get_redis_event_service", return_value=mock_redis_service),
            patch("streamarr.modules.transcoding.jobs.playback.start_transcode_container", new_callable=AsyncMock) as mock_start,
        ):
            sm.session.return_value = _fake_session_ctx(db_session)
            result = await monitor_active_transcodes()
            assert result["restarted"] == 1
            mock_start.assert_awaited_once()
            mock_session_service.mark_active.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_restart_failure_marks_failed(self):
        """Cover restart failure when retry_count >= MAX."""
        from streamarr.modules.transcoding.tasks import monitor_active_transcodes

        mock_session = MagicMock(last_retry_at=None)
        mock_session.session_id = "sess-1"
        mock_session.status = "active"
        mock_session.retry_count = 1  # Will become 2 (>= MAX_TRANSCODE_RETRIES)
        mock_session.user_guid = None
        mock_session.input_path = "/media/movie.mkv"
        mock_session.video_codec = "h264"
        mock_session.audio_codec = "aac"
        mock_session.video_bitrate = "5000k"
        mock_session.audio_bitrate = "192k"
        mock_session.start_position = 0
        mock_session.resolution = "1920x1080"
        mock_session.user_name = "test_user"
        mock_session.content_type = "movie"
        mock_session.content_id = "content-1"
        mock_session.content_title = "Test Movie"

        mock_session_service = _session_service()
        mock_session_service.get_all_sessions = AsyncMock(return_value=[mock_session])
        mock_session_service.increment_retry = AsyncMock(return_value=2)
        mock_session_service.mark_failed = AsyncMock()

        mock_computing_service = AsyncMock()
        mock_computing_service.list_tasks = AsyncMock(
            return_value=[{"task_id": mock_session.container_id, "status": "stopped"}]
        )

        db_session = _mock_session()

        @asynccontextmanager
        async def mock_computing_ctx(db):
            yield mock_computing_service

        with (
            patch(
                "streamarr.modules.transcoding.jobs.playback.get_transcoding_session_service",
                return_value=mock_session_service,
            ),
            patch("streamarr.modules.transcoding.jobs.playback.sessionmanager") as sm,
            patch("streamarr.modules.transcoding.jobs.playback.ComputingService", side_effect=mock_computing_ctx),
            patch("streamarr.modules.transcoding.jobs.playback.start_transcode_container", new_callable=AsyncMock, side_effect=Exception("restart fail")),
        ):
            sm.session.return_value = _fake_session_ctx(db_session)
            result = await monitor_active_transcodes()
            assert result["failed"] == 1
            mock_session_service.mark_failed.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_container_check_exception(self):
        """Failed inventory must not count as a crashed process."""
        from streamarr.modules.transcoding.tasks import monitor_active_transcodes

        mock_session = MagicMock(last_retry_at=None)
        mock_session.session_id = "sess-1"
        mock_session.status = "active"
        mock_session.retry_count = 0

        mock_session_service = _session_service()
        mock_session_service.get_all_sessions = AsyncMock(return_value=[mock_session])

        mock_computing_service = AsyncMock()
        mock_computing_service.list_tasks = AsyncMock(
            side_effect=Exception("container check fail")
        )

        db_session = _mock_session()

        @asynccontextmanager
        async def mock_computing_ctx(db):
            yield mock_computing_service

        with (
            patch(
                "streamarr.modules.transcoding.jobs.playback.get_transcoding_session_service",
                return_value=mock_session_service,
            ),
            patch("streamarr.modules.transcoding.jobs.playback.sessionmanager") as sm,
            patch("streamarr.modules.transcoding.jobs.playback.ComputingService", side_effect=mock_computing_ctx),
        ):
            sm.session.return_value = _fake_session_ctx(db_session)
            result = await monitor_active_transcodes()
            assert result == {"checked": 0, "restarted": 0, "failed": 0, "completed": 0}

    @pytest.mark.asyncio
    async def test_overall_exception(self):
        """Cover lines 2606-2608: overall exception handler."""
        from streamarr.modules.transcoding.tasks import monitor_active_transcodes

        with patch(
            "streamarr.modules.transcoding.jobs.playback.get_transcoding_session_service",
            side_effect=Exception("monitor fail"),
        ):
            with pytest.raises(Exception, match="monitor fail"):
                await monitor_active_transcodes()

    @pytest.mark.asyncio
    async def test_notify_failed_exception(self):
        """Cover exception when publishing transcode_failed event."""
        from streamarr.modules.transcoding.tasks import monitor_active_transcodes

        mock_session = MagicMock(last_retry_at=None)
        mock_session.session_id = "sess-1"
        mock_session.status = "active"
        mock_session.retry_count = 2
        mock_session.user_guid = str(uuid.uuid4())
        mock_session.content_id = "content-1"
        mock_session.content_title = "Movie"

        mock_session_service = _session_service()
        mock_session_service.get_all_sessions = AsyncMock(return_value=[mock_session])
        mock_session_service.increment_retry = AsyncMock(return_value=2)
        mock_session_service.mark_failed = AsyncMock()

        mock_computing_service = AsyncMock()
        mock_computing_service.get_tasks_by_label = AsyncMock(
            return_value=[{"status": "stopped"}]
        )

        mock_redis_service = AsyncMock()
        mock_redis_service.publish = AsyncMock(side_effect=Exception("redis fail"))

        db_session = _mock_session()

        @asynccontextmanager
        async def mock_computing_ctx(db):
            yield mock_computing_service

        with (
            patch(
                "streamarr.modules.transcoding.jobs.playback.get_transcoding_session_service",
                return_value=mock_session_service,
            ),
            patch("streamarr.modules.transcoding.jobs.playback.sessionmanager") as sm,
            patch("streamarr.modules.transcoding.jobs.playback.ComputingService", side_effect=mock_computing_ctx),
            patch("streamarr.modules.transcoding.jobs.playback.get_redis_event_service", return_value=mock_redis_service),
        ):
            sm.session.return_value = _fake_session_ctx(db_session)
            result = await monitor_active_transcodes()
            assert result["failed"] == 1

    @pytest.mark.asyncio
    async def test_restart_notify_exception(self):
        """Cover exception when publishing transcode_restarting event."""
        from streamarr.modules.transcoding.tasks import monitor_active_transcodes

        mock_session = MagicMock(last_retry_at=None)
        mock_session.session_id = "sess-1"
        mock_session.status = "active"
        mock_session.retry_count = 0
        mock_session.user_guid = str(uuid.uuid4())
        mock_session.input_path = "/media/movie.mkv"
        mock_session.video_codec = "h264"
        mock_session.audio_codec = "aac"
        mock_session.video_bitrate = "5000k"
        mock_session.audio_bitrate = "192k"
        mock_session.start_position = 0
        mock_session.resolution = "1920x1080"
        mock_session.user_name = "test_user"
        mock_session.content_type = "movie"
        mock_session.content_id = "content-1"
        mock_session.content_title = "Movie"

        mock_session_service = _session_service()
        mock_session_service.get_all_sessions = AsyncMock(return_value=[mock_session])
        mock_session_service.increment_retry = AsyncMock(return_value=1)
        mock_session_service.mark_active = AsyncMock()

        mock_computing_service = AsyncMock()
        mock_computing_service.get_tasks_by_label = AsyncMock(
            return_value=[{"status": "stopped"}]
        )

        mock_redis_service = AsyncMock()
        mock_redis_service.publish = AsyncMock(side_effect=Exception("redis fail"))

        db_session = _mock_session()

        @asynccontextmanager
        async def mock_computing_ctx(db):
            yield mock_computing_service

        with (
            patch(
                "streamarr.modules.transcoding.jobs.playback.get_transcoding_session_service",
                return_value=mock_session_service,
            ),
            patch("streamarr.modules.transcoding.jobs.playback.sessionmanager") as sm,
            patch("streamarr.modules.transcoding.jobs.playback.ComputingService", side_effect=mock_computing_ctx),
            patch("streamarr.modules.transcoding.jobs.playback.get_redis_event_service", return_value=mock_redis_service),
            patch("streamarr.modules.transcoding.jobs.playback.start_transcode_container", new_callable=AsyncMock),
        ):
            sm.session.return_value = _fake_session_ctx(db_session)
            result = await monitor_active_transcodes()
            assert result["restarted"] == 1


@pytest.mark.asyncio
async def test_retry_queue_failure_keeps_pending_and_continues(monkeypatch):
    from datetime import UTC, datetime, timedelta

    from streamarr.modules.downloads import tasks as worker
    from streamarr.modules.downloads.models.downloads import DownloadStatus

    db = _mock_session()
    pending = [
        SimpleNamespace(guid=uuid.uuid4(), type=kind, created_at=datetime.now(UTC) - timedelta(minutes=20),
                        media_release_link_guid=uuid.uuid4(), title="Demo", user_guid=None,
                        status=DownloadStatus.PENDING)
        for kind in ("MOVIES", "EPISODES", "MUSIC")
    ]
    db.execute.return_value.scalars.return_value.all.return_value = pending
    monkeypatch.setattr(worker, "sessionmanager", SimpleNamespace(session=lambda: _fake_session_ctx(db)))
    monkeypatch.setattr(worker.add_download, "kiq", AsyncMock(side_effect=ConnectionError("offline")))
    monkeypatch.setattr(worker.add_show_download, "kiq", AsyncMock())
    monkeypatch.setattr(worker.add_music_download, "kiq", AsyncMock())
    result = await worker.retry_stuck_downloads()
    assert result == {"stuck": 3, "retried": 2, "failed": 0, "enqueue_errors": 1}
    assert pending[0].status == DownloadStatus.PENDING
    worker.add_show_download.kiq.assert_awaited_once_with(str(pending[1].media_release_link_guid), None)
    worker.add_music_download.kiq.assert_awaited_once_with(str(pending[2].media_release_link_guid), None)
