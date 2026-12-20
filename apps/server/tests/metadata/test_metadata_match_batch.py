"""Run the matcher with real SQL and detached candidates, but no external calls."""

import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import async_sessionmaker

from streamarr.modules.media.models.media import (
    MediaExternalId,
    MediaFile,
    MediaItem,
    MediaType,
)
from streamarr.modules.media.services.person import PersonService
from streamarr.modules.metadata import tasks
from streamarr.modules.metadata.jobs import metadata_match as matcher
from streamarr.modules.playback.models.viewing_history import ViewingHistory
from streamarr.modules.playback.services.viewing_history import ViewingHistoryService
from streamarr.modules.users.services.permission import PermissionService
from tests.metadata.tmdb_stub import tmdb_stub


@pytest.fixture
def tmdb(monkeypatch, test_db_engine):
    service = AsyncMock()
    monkeypatch.setattr(
        matcher,
        "sessionmanager",
        SimpleNamespace(session=async_sessionmaker(test_db_engine)),
    )
    monkeypatch.setattr(matcher, "get_tmdb_api_key", AsyncMock(return_value="test"))
    monkeypatch.setattr(matcher, "TMDB", lambda **kwargs: service)
    return service


def item(db, title, path=None, kind=MediaType.MOVIES, parent=None):
    row = MediaItem(guid=uuid.uuid4(), title=title, media_type=kind, parent_guid=parent)
    db.add(row)
    if path:
        db.add(
            MediaFile(media_item_guid=row.guid, file_path=path, file_name="test.mkv")
        )
    return row.guid


async def test_batch_uses_two_reads_for_movies_and_nested_episodes(
    db_session, test_db_engine, tmdb
):
    for i in range(20):
        item(db_session, f"Film {i}", f"/movies/[tmdbid-{i + 1}]/test.mkv")
    show = item(db_session, "Show", kind=MediaType.SHOWS)
    season = item(db_session, "Season", kind=MediaType.SEASONS, parent=show)
    item(
        db_session,
        "Episode",
        "/shows/[tmdbid-99]/S01/test.mkv",
        MediaType.EPISODES,
        season,
    )
    await db_session.commit()
    queries = []

    def count(_conn, _cursor, statement, _params, _context, _many):
        queries.append(statement)

    event.listen(test_db_engine.sync_engine, "before_cursor_execute", count)
    try:
        report = await matcher.match_media_items_impl(allow_search=False)
    finally:
        event.remove(test_db_engine.sync_engine, "before_cursor_execute", count)
    assert report["matched"] == report["considered"] == 21
    assert len(queries) == 2
    assert all(query.lstrip().startswith("SELECT") for query in queries)
    tmdb.search_movies.assert_not_awaited()
    tmdb.search_shows.assert_not_awaited()
    tmdb.find_by_external_id.assert_not_awaited()


async def test_preview_and_write_agree_on_taken_and_duplicate_ids(db_session, tmdb):
    for title, key in [
        ("First", "12"),
        ("Duplicate", "12"),
        ("Taken", "17"),
        ("Other", "23"),
        ("Bad", "oops"),
    ]:
        item(db_session, title, f"/movies/{title} [tmdbid-{key}]/test.mkv")
    existing = item(db_session, "Existing")
    db_session.add(
        MediaExternalId(
            media_item_guid=existing,
            media_type=MediaType.MOVIES,
            provider="tmdb",
            external_id="17",
        )
    )
    await db_session.commit()
    enqueue = AsyncMock()
    preview = await matcher.match_media_items_impl(
        allow_search=False, enqueue_metadata=enqueue
    )
    enqueue.assert_not_awaited()
    report = await matcher.match_media_items_impl(
        dry_run=False, allow_search=False, enqueue_metadata=enqueue
    )
    assert report["outcomes"] == preview["outcomes"]
    assert report["considered"] == 5
    assert report["matched"] == enqueue.await_count == 2
    assert report["skipped"] == 3
    tmdb.find_by_external_id.assert_not_awaited()
    assert sorted(await db_session.scalars(select(MediaExternalId.external_id))) == [
        "12",
        "17",
        "23",
    ]


async def test_match_uses_stored_imdb_without_guessing_from_title(db_session, tmdb):
    movie = MediaItem(title="Local", media_type=MediaType.MOVIES)
    db_session.add(
        MediaExternalId(media_item=movie, provider="imdb", external_id="tt0000604")
    )
    await db_session.commit()
    tmdb.find_by_external_id.return_value = {"movie_results": [{"id": 604}]}
    report = await matcher.match_media_items_impl(dry_run=False, allow_search=False)
    assert report["matched"] == 1
    tmdb.find_by_external_id.assert_awaited_once_with("tt0000604", "imdb_id")
    tmdb.search_movies.assert_not_awaited()
    assert sorted(await db_session.scalars(select(MediaExternalId.external_id))) == [
        "604",
        "tt0000604",
    ]


async def test_contradictory_local_ids_never_fall_back_to_title(db_session, tmdb):
    guid = item(db_session, "Local", "/movies/Local {imdb-tt0000604}/movie.mkv")
    db_session.add(
        MediaExternalId(
            media_item_guid=guid,
            media_type=MediaType.MOVIES,
            provider="imdb",
            external_id="tt0000605",
        )
    )
    await db_session.commit()
    report = await matcher.match_media_items_impl(dry_run=False, allow_search=True)
    assert report["ambiguous"] == 1 and not report["matched"]
    tmdb.find_by_external_id.assert_not_awaited()
    tmdb.search_movies.assert_not_awaited()


async def test_tmdb_batch_reserves_numbers_per_type(db_session, tmdb):
    episode = item(db_session, "Episode", kind=MediaType.EPISODES)
    db_session.add(
        MediaExternalId(
            media_item_guid=episode,
            media_type=MediaType.EPISODES,
            provider="tmdb",
            external_id="42",
        )
    )
    for kind in (MediaType.MOVIES, MediaType.SHOWS, MediaType.MOVIES):
        item(db_session, kind.value, f"/{kind.value}/[tmdbid-42]/test.mkv", kind)
    await db_session.commit()
    preview = await matcher.match_media_items_impl(allow_search=False)
    saved = await matcher.match_media_items_impl(allow_search=False, dry_run=False)
    assert saved["outcomes"] == preview["outcomes"]
    assert saved["matched"] == 2 and saved["skipped"] == 1
    assert set(await db_session.scalars(select(MediaExternalId.media_type))) == {
        MediaType.MOVIES,
        MediaType.SHOWS,
        MediaType.EPISODES,
    }


async def test_do_not_replace_assignment_made_during_lookup(db_session, tmdb):
    target = item(db_session, "Show", "/shows/[tvdbid-321]/test.mkv", MediaType.SHOWS)
    await db_session.commit()

    async def manual_assignment(*_args):
        db_session.add(
            MediaExternalId(
                media_item_guid=target,
                media_type=MediaType.SHOWS,
                provider="tmdb",
                external_id="456",
            )
        )
        await db_session.commit()
        return {"tv_results": [{"id": 789}]}

    tmdb.find_by_external_id.side_effect = manual_assignment
    report = await matcher.match_media_items_impl(dry_run=False, allow_search=False)
    assert report["skipped"] == 1
    assert list(await db_session.scalars(select(MediaExternalId.external_id))) == [
        "456"
    ]


async def test_invalid_provider_results_are_not_stored(db_session, tmdb):
    item(db_session, "Missing (2000)", "/shows/[tvdbid-321]/test.mkv", MediaType.SHOWS)
    item(db_session, "Unknown (2020)")
    await db_session.commit()
    tmdb.find_by_external_id.return_value = {"tv_results": [{"name": "Missing"}]}
    tmdb.search_shows.return_value = {"results": []}
    tmdb.search_movies.return_value = {
        "results": [{"id": None, "title": "Unknown", "release_date": "2020-01-01"}]
    }
    report = await matcher.match_media_items_impl(dry_run=False)
    assert report["matched"] == 0
    assert report["not_found"] == 2
    assert not list(await db_session.scalars(select(MediaExternalId.external_id)))


async def test_braced_imdb_match_enriches_existing_continue_watching_entry(
    db_session, tmdb, test_user, monkeypatch
):
    guid = item(
        db_session, "Original", "/movies/Original (2001) {imdb-tt0000123}/movie.mkv"
    )
    db_session.add(
        ViewingHistory(
            user_guid=test_user.guid,
            media_item_guid=guid,
            progress_seconds=900,
            duration_seconds=3600,
            progress_percentage=25,
        )
    )
    await db_session.commit()
    tmdb.find_by_external_id.return_value = {
        "movie_results": [{"id": 42, "title": "Translated"}]
    }
    provider = tmdb_stub()
    provider.get_movie_details.return_value = {
        "id": 42,
        "title": "Translated",
        "poster_path": "/poster.jpg",
        "backdrop_path": "/background.jpg",
        "credits": {"cast": [{"id": 3, "name": "Actor", "character": "Hero"}]},
    }
    monkeypatch.setattr(tasks, "sessionmanager", matcher.sessionmanager)
    monkeypatch.setattr(
        tasks, "_refresh_provider", AsyncMock(return_value=(provider, "tmdb"))
    )
    enqueue = AsyncMock(side_effect=tasks.refresh_media_item_metadata)
    report = await matcher.match_media_items_impl(
        dry_run=False, allow_search=False, enqueue_metadata=enqueue
    )
    assert report["matched"] == 1
    tmdb.find_by_external_id.assert_awaited_once_with("tt0000123", "imdb_id")
    tmdb.search_movies.assert_not_awaited()
    enqueue.assert_awaited_once_with(str(guid))
    assert (await db_session.scalars(select(MediaExternalId))).one().external_id == "42"

    async with matcher.sessionmanager.session() as reader:
        (entry,) = await ViewingHistoryService(reader).get_continue_watching(
            test_user,
            await PermissionService(reader).resolve_user_permissions(test_user.guid),
            content_type="movie",
        )
        assert entry.media_item.guid == guid
        assert entry.history.progress_seconds == 900
        assert entry.media_item.title == "Translated"
        assert entry.media_item.poster_path == "/poster.jpg"
        assert entry.media_item.backdrop_path == "/background.jpg"
        (role,) = await PersonService(reader).get_cast_for_media(guid)
        assert role.character == "Hero"
        assert (await reader.scalars(select(MediaFile))).one().media_item_guid == guid
