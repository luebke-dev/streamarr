"""Drive the registered index jobs through the actual admin task API."""

from contextlib import nullcontext
from unittest.mock import AsyncMock, MagicMock

import pytest

from streamarr.infrastructure.messaging.broker import broker, worker_task
from streamarr.infrastructure.messaging.task_progress import _CANCELLABLE
from streamarr.modules.media.models.media import (
    INDEXED_MEDIA_TYPES,
    MediaItem,
    MediaType,
)
from streamarr.modules.search import tasks
from streamarr.modules.search.schemas.search import SearchType
from streamarr.modules.search.services import reindex
from streamarr.modules.search.services.reindex import reindex_catalog


@pytest.fixture
def index(monkeypatch):
    service = MagicMock()
    service.bulk_index = AsyncMock(
        side_effect=lambda rows: {"success": len(rows), "failed": 0}
    )
    monkeypatch.setattr(reindex, "elasticsearch_service", service)
    return service


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("scope", "kinds"),
    [
        ("movies", {MediaType.MOVIES}),
        ("shows", {MediaType.SHOWS, MediaType.SEASONS, MediaType.EPISODES}),
        ("games", {MediaType.GAMES}),
        ("music", {MediaType.ARTISTS, MediaType.ALBUMS, MediaType.SONGS}),
        ("books", {MediaType.AUTHORS, MediaType.BOOKS, MediaType.AUDIOBOOK_CHAPTERS}),
        ("all", set(INDEXED_MEDIA_TYPES)),
    ],
)
async def test_reindex_catalog_scopes(
    db_session, index, scope, kinds, monkeypatch, client, admin_headers, task_outbox
):
    db_session.add_all(
        MediaItem(media_type=kind, title=kind.value) for kind in MediaType
    )
    await db_session.commit()
    job = f"reindex_{scope}"
    assert job in _CANCELLABLE
    reply = await client.post(f"/api/tasks/{job}/run", headers=admin_headers)
    assert reply.status_code == 200
    task_outbox.assert_awaited_once()
    message = broker.formatter.loads(task_outbox.await_args.args[0].message)
    assert message.labels["streamarr_category"] == "search"
    assert message.task_name == f"streamarr.worker:{job}"
    monkeypatch.setattr(
        tasks.sessionmanager, "session", lambda: nullcontext(db_session)
    )
    report = await worker_task(message.task_name).original_func()
    stats = reindex.ReindexStats.model_validate(report)
    rows = [row for call in index.bulk_index.await_args_list for row in call.args[0]]
    assert len(rows) == len(kinds)
    assert {row.media_type for row in rows} == kinds
    assert stats.movies_indexed == int(MediaType.MOVIES in kinds)
    assert stats.shows_indexed == (3 if MediaType.SHOWS in kinds else 0)
    assert stats.games_indexed == int(MediaType.GAMES in kinds)
    assert stats.music_indexed == (3 if MediaType.ARTISTS in kinds else 0)
    assert stats.books_indexed == (3 if MediaType.BOOKS in kinds else 0)
    assert stats.total_time_seconds >= 0


@pytest.mark.asyncio
@pytest.mark.parametrize("scope", list(SearchType))
async def test_normal_user_cannot_request_rebuild(
    client, user_headers, task_outbox, scope
):
    reply = await client.post(
        f"/api/tasks/reindex_{scope.value}/run", headers=user_headers
    )
    assert reply.status_code == 403
    task_outbox.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("scope", list(SearchType))
async def test_empty_reindex(db_session, index, scope):
    stats = await reindex_catalog(db_session, scope)
    assert stats.movies_indexed == stats.shows_indexed == stats.books_indexed == 0
    assert stats.games_indexed == stats.music_indexed == 0
    index.bulk_index.assert_not_awaited()


@pytest.mark.asyncio
async def test_unavailable_catalog_cannot_report_success(db_session, index):
    index.client = None
    index.initialize = AsyncMock()
    with pytest.raises(RuntimeError, match="unavailable"):
        await reindex_catalog(db_session)
    index.initialize.assert_awaited_once()
    index.bulk_index.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("scope", list(SearchType))
async def test_reindex_database_error_is_reported(
    db_session, index, scope, monkeypatch
):
    monkeypatch.setattr(
        db_session, "scalars", AsyncMock(side_effect=RuntimeError("db error"))
    )
    with pytest.raises(RuntimeError, match="Failed to reindex"):
        await reindex_catalog(db_session, scope)
    index.bulk_index.assert_not_awaited()


@pytest.mark.asyncio
async def test_rebuild_uses_stable_pages_and_counts_partial_failures(
    db_session, index, monkeypatch
):
    monkeypatch.setattr(reindex, "INDEX_BATCH_SIZE", 3)
    items = [
        MediaItem(media_type=MediaType.MOVIES, title="Same title") for _ in range(7)
    ]
    db_session.add_all(items)
    await db_session.commit()
    index.bulk_index.side_effect = [
        {"success": 2, "failed": 1},
        {"success": 3, "failed": 0},
        {"success": 1, "failed": 0},
    ]
    stats = await reindex_catalog(db_session, SearchType.MOVIES)
    pages = [call.args[0] for call in index.bulk_index.await_args_list]
    assert [len(rows) for rows in pages] == [3, 3, 1]
    assert [item.guid for rows in pages for item in rows] == sorted(
        item.guid for item in items
    )
    assert stats.movies_indexed == 6 and stats.movies_failed == 1
    assert not db_session.in_transaction()


@pytest.mark.asyncio
async def test_cancel_between_pages(db_session, index, monkeypatch):
    monkeypatch.setattr(reindex, "INDEX_BATCH_SIZE", 1)
    checkpoint = AsyncMock(side_effect=[False, True])
    monkeypatch.setattr(reindex, "checkpoint", checkpoint)
    db_session.add_all(
        MediaItem(media_type=MediaType.MOVIES, title=str(n)) for n in range(2)
    )
    await db_session.commit()
    stats = await reindex_catalog(db_session, SearchType.MOVIES)
    assert stats.movies_indexed == 1
    checkpoint.assert_awaited_with(1)
    index.bulk_index.assert_awaited_once()
