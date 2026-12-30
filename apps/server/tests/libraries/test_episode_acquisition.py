"""Episode acquisition: the path that makes series automation possible.

Before the hierarchy got its own `SEASONS`/`EPISODES` types, episodes were stored
as `SHOWS`. Several places only ever listed `MOVIES`/`SHOWS`, so once episodes had
their own type every episode release search skipped itself: no releases were
stored, no quality profile could match, and no episode was ever grabbed - by RSS,
by the reconcile sweep or by hand.
"""

import asyncio
import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.acquisition.services.release_search import ReleaseSearchService
from streamarr.modules.acquisition.services.rss_sync import (
    RssSyncResult,
    RssSyncService,
)
from streamarr.modules.indexers.services.indexer import IndexerService
from streamarr.modules.libraries.types.movies import MovieLibraryPlugin
from streamarr.modules.media.models.media import MediaItem, MediaType


async def _show_tree(db: AsyncSession, *, with_file: bool = False):
    """Show -> Season 1 -> Episode 3, optionally with an existing file."""
    from streamarr.modules.media.models.media import MediaFile

    show = MediaItem(title="Silo", media_type=MediaType.SHOWS)
    db.add(show)
    await db.flush()
    season = MediaItem(
        title="Staffel 1", media_type=MediaType.SEASONS,
        parent_guid=show.guid, sequence_number=1,
    )
    db.add(season)
    await db.flush()
    episode = MediaItem(
        title="Freiheitstag", media_type=MediaType.EPISODES,
        parent_guid=season.guid, sequence_number=3,
    )
    db.add(episode)
    await db.flush()
    if with_file:
        db.add(MediaFile(
            guid=uuid.uuid4(), media_item_guid=episode.guid,
            file_path="/library/shows/Silo/S01E03.mkv", file_name="S01E03.mkv",
        ))
        await db.flush()
    return show, season, episode


class TestEpisodeReleaseSearch:
    async def test_episodes_are_searchable(self, db_session: AsyncSession):
        _, _, episode = await _show_tree(db_session)
        svc = ReleaseSearchService(db_session)
        assert svc._is_searchable(episode) is True

    async def test_seasons_are_searchable(self, db_session: AsyncSession):
        _, season, _ = await _show_tree(db_session)
        svc = ReleaseSearchService(db_session)
        assert svc._is_searchable(season) is True

    async def test_a_root_show_is_still_skipped_unless_forced(
        self, db_session: AsyncSession
    ):
        show, _, _ = await _show_tree(db_session)
        svc = ReleaseSearchService(db_session)
        assert svc._is_searchable(show) is False
        assert svc._is_searchable(show, force=True) is True

    async def test_show_context_resolves_season_and_episode(
        self, db_session: AsyncSession
    ):
        """Without this the caller refuses to search at all."""
        _, _, episode = await _show_tree(db_session)
        svc = ReleaseSearchService(db_session)
        ids: dict[str, str | None] = {}
        context = await svc._resolve_show_context(episode, ids)

        assert context["show_title"] == "Silo"
        assert context["season_number"] == 1
        assert context["episode_number"] == 3

    async def test_show_context_for_a_season_has_no_episode(
        self, db_session: AsyncSession
    ):
        _, season, _ = await _show_tree(db_session)
        svc = ReleaseSearchService(db_session)
        context = await svc._resolve_show_context(season, {})

        assert context["season_number"] == 1
        assert context["episode_number"] is None

    def test_episodes_use_the_shows_plugin_for_metadata(self):
        """No plugin means no release metadata, hence "480p" and a profile reject."""
        from streamarr.modules.libraries.types import get_plugin_for_media_type
        from streamarr.modules.libraries.types.shows import ShowLibraryPlugin

        assert isinstance(get_plugin_for_media_type(MediaType.EPISODES), ShowLibraryPlugin)
        assert isinstance(get_plugin_for_media_type(MediaType.SEASONS), ShowLibraryPlugin)
        assert isinstance(get_plugin_for_media_type(MediaType.MOVIES), MovieLibraryPlugin)


async def _watched_leaves(db, matched):
    from unittest.mock import patch

    from streamarr.modules.acquisition.tasks import process_rss_release

    with patch.object(process_rss_release, "kiq") as jobs:
        await RssSyncService(db)._enqueue_matches(
            matched, set(), set(matched), 0, RssSyncResult()
        )
        return [uuid.UUID(call.args[0]) for call in jobs.await_args_list]


class TestRssAnnouncedEpisode:
    async def test_a_feed_hit_resolves_to_the_announced_episode(
        self, db_session: AsyncSession
    ):
        """A feed item means "this episode is out", not "backfill the whole show"."""
        show, _, episode = await _show_tree(db_session)

        leaves = await _watched_leaves(db_session, {
            show.guid: ["Silo.S01E03.1080p.WEB.H264-GLHF"],
        })

        assert leaves == [episode.guid]

    async def test_an_already_imported_episode_is_not_grabbed_again(
        self, db_session: AsyncSession
    ):
        show, _, _ = await _show_tree(db_session, with_file=True)

        leaves = await _watched_leaves(db_session, {
            show.guid: ["Silo.S01E03.1080p.WEB.H264-GLHF"],
        })

        assert leaves == []

    async def test_an_unknown_episode_does_not_fall_back_to_the_whole_show(
        self, db_session: AsyncSession
    ):
        show, _, _ = await _show_tree(db_session)

        leaves = await _watched_leaves(db_session, {
            show.guid: ["Silo.S09E99.1080p.WEB.H264-GLHF"],
        })

        assert leaves == []

    async def test_a_movie_root_is_its_own_leaf(self, db_session: AsyncSession):
        movie = MediaItem(title="Heat", media_type=MediaType.MOVIES)
        db_session.add(movie)
        await db_session.flush()

        leaves = await _watched_leaves(db_session, {
            movie.guid: ["Heat.1995.1080p.BluRay.x264-GRP"],
        })

        assert leaves == [movie.guid]


class TestPromotionRecordsProvenance:
    @pytest.mark.parametrize("kind", ["MOVIES", "SHOWS", "MUSIC"])
    async def test_promotion_uses_real_directories(self, kind, db_session, tmp_path):
        from pathlib import Path

        from streamarr.modules.libraries.models.library import Library
        from streamarr.modules.libraries.types import get_plugin_instance
        from streamarr.modules.media.models.media import MediaFile

        root = tmp_path / "library"
        root.mkdir()
        sibling = tmp_path / "library-downloads"
        sibling.mkdir()
        db_session.add(Library(
            guid=uuid.uuid4(), name=kind, type=kind, plugin_id=kind.lower(),
            path=str(root), enabled=True, created_at=datetime.now(UTC), updated_at=datetime.now(UTC),
        ))
        if kind == "SHOWS":
            _, _, item = await _show_tree(db_session)
        else:
            item = MediaItem(
                title="Demo", media_type=MediaType.MOVIES if kind == "MOVIES" else MediaType.SONGS
            )
            db_session.add(item)
            await db_session.flush()

        plugin = get_plugin_instance(kind)
        source = sibling / ("demo.flac" if kind == "MUSIC" else "demo.mkv")
        source.write_bytes(b"fixture")
        file = MediaFile(
            guid=uuid.uuid4(), media_item_guid=item.guid,
            file_path=str(source), file_name=source.name, file_size=7,
        )
        db_session.add(file)
        await db_session.commit()
        result = await plugin.promote_to_library(file, db_session)
        assert result["success"], result
        target = Path(file.file_path)
        assert root in target.parents
        assert await asyncio.to_thread(target.read_bytes) == b"fixture"
        assert (await plugin.promote_to_library(file, db_session))["already_in_library"]
        assert file.file_path == str(target)

        symlink = root / source.name
        symlink.symlink_to(source)
        file.file_path = str(symlink)
        assert not (await plugin.promote_to_library(file, db_session))["success"]
        assert file.file_path == str(symlink)
        assert source.read_bytes() == b"fixture"

    async def test_promote_special_matches_naming_preview(self, db_session: AsyncSession, tmp_path):
        from streamarr.modules.libraries.models.library import Library
        from streamarr.modules.libraries.types.shows import ShowLibraryPlugin
        from streamarr.modules.media.models.media import MediaFile
        from streamarr.modules.settings.services.store import SettingsService

        root = tmp_path / "shows"
        root.mkdir()
        db_session.add(Library(
            guid=uuid.uuid4(), name="Shows", type="SHOWS", plugin_id="shows",
            path=str(root), enabled=True, created_at=datetime.now(UTC), updated_at=datetime.now(UTC),
        ))
        _, season, episode = await _show_tree(db_session)
        season.sequence_number = 0
        source = tmp_path / "special.mkv"
        source.write_bytes(b"special")
        media_file = MediaFile(
            guid=uuid.uuid4(), media_item_guid=episode.guid,
            file_path=str(source), file_name=source.name, file_size=7,
        )
        db_session.add(media_file)
        await db_session.commit()
        settings = SettingsService(db_session)
        await settings.set("plugin.shows.naming.series_folder", "{series_title}")
        await settings.set("plugin.shows.naming.season_folder", "Season {season_number_2}")
        await settings.set("plugin.shows.naming.episode_file", "S{season_2}E{episode_2}")

        result = await ShowLibraryPlugin().promote_to_library(media_file, db_session)
        assert result["success"], result
        target = root / "Silo" / "Season 00" / "S00E03.mkv"
        assert media_file.file_path == str(target)
        assert target.read_bytes() == b"special"

    async def test_promote_sets_imported_at_and_library(
        self, db_session: AsyncSession, tmp_path
    ):
        """A promoted file must look imported and belong to a library root."""
        from streamarr.modules.libraries.models.library import Library
        from streamarr.modules.media.models.media import MediaFile

        library_path = tmp_path / "library"
        library_path.mkdir()
        library = Library(
            guid=uuid.uuid4(), name="Filme", type="MOVIES", plugin_id="movies",
            path=str(library_path), enabled=True,
            created_at=datetime.now(UTC), updated_at=datetime.now(UTC),
        )
        db_session.add(library)

        movie = MediaItem(
            title="Heat", media_type=MediaType.MOVIES,
        )
        db_session.add(movie)
        await db_session.flush()

        source = tmp_path / "downloads" / "Heat.1995.mkv"
        source.parent.mkdir()
        source.write_bytes(b"payload")
        media_file = MediaFile(
            guid=uuid.uuid4(), media_item_guid=movie.guid,
            file_path=str(source), file_name=source.name, file_size=7,
        )
        db_session.add(media_file)
        await db_session.commit()

        plugin = MovieLibraryPlugin()
        result = await plugin.promote_to_library(media_file, db_session)

        assert result["success"] is True
        assert str(library_path) in media_file.file_path
        assert media_file.imported_at is not None
        assert media_file.library_root == str(library_path)
        assert str(media_file.library_guid) == str(library.guid)


class TestRssCategoryGroups:
    def test_movie_show_and_game_feeds_are_requested_separately(self):
        """One combined request lets TV dominate the window and hides every movie."""
        class _Cat:
            def __init__(self, cid, kind):
                self.newznab_category_id = cid
                self.category_type = kind

        class _Indexer:
            categories = [
                _Cat(2000, "movie"),
                _Cat(5000, "show"),
                _Cat(3000, "music"),
                _Cat(4050, "game"),
                _Cat(1000, "game"),
                _Cat(4050, "game"),
            ]

        groups = IndexerService._rss_category_groups(_Indexer())
        assert sorted(groups) == ["1000,4050", "2000", "5000"]

    def test_without_relevant_categories_one_unfiltered_request(self):
        class _Indexer:
            categories = []

        assert IndexerService._rss_category_groups(_Indexer()) == [None]


def test_feed_matches_longest_whole_title():
    roots = {"star": "short", "star trek": "series"}
    assert RssSyncService._match_title("Star.Trek.S02E04.1080p", roots) == "series"
    assert RssSyncService._match_title("Starlight.S02E04", roots) is None


async def test_legacy_episode_matches_scene_number_without_renaming_release(db_session, monkeypatch):
    from unittest.mock import AsyncMock

    show, season, episode = await _show_tree(db_session)
    season.media_type = episode.media_type = MediaType.SHOWS
    season.sequence_number = None
    season.release_date = datetime(2023, 1, 1, tzinfo=UTC)
    show.extra_data = {"monitoring": {"mapping": {"3x5": [1, 3]}}}
    await db_session.flush()
    service = ReleaseSearchService(db_session)
    ids = {"tvdb": None, "imdb": None}
    assert service._validate_external_ids(episode, ids)
    execute = AsyncMock(wraps=db_session.execute)
    monkeypatch.setattr(db_session, "execute", execute)
    context = await service._resolve_show_context(episode, ids)
    assert context["parent_date"].year == 2023
    indexer = AsyncMock()
    await service._search_indexers(episode, indexer, ids, context)
    assert indexer.search_shows.await_args.kwargs["query"] == "Silo S03E05"

    release = {"title": "Silo.S03E05.1080p.WEB-DL.x264-GROUP", "size": 1_500_000_000}
    original = release.copy()
    [(result, _)] = await service._match_releases(episode, [release], ids, context)
    assert result is release and result == original
    assert execute.await_count == 1


async def test_cyclic_episode_does_not_resolve_a_show(db_session):
    _, season, episode = await _show_tree(db_session)
    season.parent_guid = episode.guid
    context = await ReleaseSearchService(db_session)._resolve_show_context(episode, {})
    assert context["show"] is None


async def test_legacy_season_title_is_shared_by_search_and_import(db_session):
    from pathlib import Path

    from streamarr.modules.downloads.services.download import DownloadService
    from streamarr.modules.libraries.services.video_import import episode_plan

    show, season, episode = await _show_tree(db_session)
    season.media_type = episode.media_type = MediaType.SHOWS
    season.sequence_number = None
    show.extra_data = {"monitoring": {"mapping": {"3x5": [1, 3]}}}
    await db_session.flush()
    service = DownloadService(db_session)
    assert await service._expected_release_title(episode) == "Silo S01E03"
    path = Path("Silo.S03E05.mkv")
    assert await episode_plan(db_session, episode, [path], service) == {episode: path}
    assert await episode_plan(db_session, episode, [Path("Silo.S03E06.mkv")], service) == {}
