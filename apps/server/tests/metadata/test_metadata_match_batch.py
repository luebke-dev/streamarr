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
from streamarr.modules.metadata.jobs import metadata_match as matcher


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

    def count(conn, cursor, statement, params, context, many):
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
        MediaExternalId(media_item_guid=existing, provider="tmdb", external_id="17")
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
    assert sorted(await db_session.scalars(select(MediaExternalId.external_id))) == [
        "12",
        "17",
        "23",
    ]


async def test_do_not_replace_assignment_made_during_lookup(db_session, tmdb):
    target = item(db_session, "Show", "/shows/[tvdbid-321]/test.mkv", MediaType.SHOWS)
    await db_session.commit()

    async def manual_assignment(*args):
        db_session.add(
            MediaExternalId(media_item_guid=target, provider="tmdb", external_id="456")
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


async def test_braced_imdb_id_is_identified_without_title_search(db_session, tmdb):
    guid = item(
        db_session, "Original", "/movies/Original (2001) {imdb-tt0000123}/movie.mkv"
    )
    await db_session.commit()
    tmdb.find_by_external_id.return_value = {
        "movie_results": [{"id": 42, "title": "Translated"}]
    }
    enqueue = AsyncMock()
    report = await matcher.match_media_items_impl(
        dry_run=False, allow_search=False, enqueue_metadata=enqueue
    )
    assert report["matched"] == 1
    tmdb.find_by_external_id.assert_awaited_once_with("tt0000123", "imdb_id")
    tmdb.search_movies.assert_not_awaited()
    enqueue.assert_awaited_once_with(str(guid))
    assert (await db_session.scalars(select(MediaExternalId))).one().external_id == "42"
