"""Streaming search latency, visibility and query-count contracts."""

import asyncio
import json
from unittest.mock import AsyncMock, MagicMock

import pytest
from starlette.background import BackgroundTasks

from streamarr.infrastructure.http.http import reset_circuit_breakers
from streamarr.modules.media.models.media import MediaExternalId, MediaItem, MediaType
from streamarr.modules.search.routes.search import _stream_search
from streamarr.modules.search.schemas.search import SearchRequest, SearchType
from streamarr.modules.search.services.provider_search import _sections, catalog_section
from streamarr.modules.search.services.search import SearchService


@pytest.fixture(autouse=True)
def reset_provider_cache():
    _sections.clear()
    reset_circuit_breakers()
    yield
    _sections.clear()
    reset_circuit_breakers()


@pytest.mark.asyncio
async def test_batch_does_not_mix_movie_and_series_or_touch_db_after_response(
    db_session,
):
    movie = MediaItem(title="One", media_type=MediaType.MOVIES)
    db_session.add(movie)
    await db_session.flush()
    db_session.add(
        MediaExternalId(
            provider="tmdb",
            external_id="42",
            media_type=movie.media_type,
            media_item_guid=movie.guid,
        )
    )
    await db_session.flush()
    service = SearchService(db_session)
    service._active_library_types = {"MOVIES", "SHOWS", "MUSIC"}
    service._acquire_import_lock = AsyncMock(return_value=True)
    service._dispatch_import = AsyncMock()
    hits = [{"type": "movies", "tmdb_id": n} for n in range(1, 50)]
    hits.append({"type": "shows", "tmdb_id": 42})
    db_session.execute = AsyncMock(wraps=db_session.execute)
    background = BackgroundTasks()
    await service._queue_imports(
        hits + [hits[-1]], SearchType.ALL, background_tasks=background
    )
    await service.enrich_with_library_status(hits)
    assert db_session.execute.await_count == 1
    assert hits[41]["id"] == str(movie.guid)
    assert "id" not in hits[-1]
    service._acquire_import_lock.assert_not_awaited()
    await background()
    assert db_session.execute.await_count == 1
    assert service._dispatch_import.await_count == 49
    service._dispatch_import.assert_any_await(SearchType.SHOWS, 42)
    assert all(
        call.args != (SearchType.MOVIES, 42)
        for call in service._dispatch_import.await_args_list
    )


@pytest.mark.asyncio
async def test_local_tabs_share_filters_counts_and_do_not_load_release_data(db_session):
    db_session.add_all(
        [
            MediaItem(title="Orbit", media_type=MediaType.MOVIES),
            MediaItem(title="Orbit", media_type=MediaType.SHOWS),
            MediaItem(title="Orbit", media_type=MediaType.BOOKS),
            MediaItem(title="Other", media_type=MediaType.MOVIES),
        ]
    )
    await db_session.flush()
    db_session.expunge_all()
    service = SearchService(db_session)
    db_session.execute = AsyncMock(wraps=db_session.execute)
    page = await service.browse_local(
        SearchRequest(query="Orbit", media_type="MOVIES", with_facets=True),
        allowed_libraries=["movies", "series"],
    )
    assert page["total"] == 1
    assert [row["type"] for row in page["hits"]] == ["movies"]
    assert page["facets"]["types"] == [
        {"key": "movies", "doc_count": 1},
        {"key": "shows", "doc_count": 1},
    ]
    sql = [str(call.args[0]).lower() for call in db_session.execute.await_args_list]
    assert sum("count(" in statement for statement in sql) == 1
    assert any("group by" in statement for statement in sql)
    db_session.execute.reset_mock()
    first = await service.browse_local(
        SearchRequest(query="Orbit"), allowed_libraries=["movies"]
    )
    assert first["total"] == 1
    assert not any(
        "count(" in str(call.args[0]).lower()
        for call in db_session.execute.await_args_list
    )
    empty = await service.browse_local(
        SearchRequest(query="Orbit", page=2), allowed_libraries=["movies"]
    )
    assert empty["total"] == 1 and not empty["hits"]


@pytest.mark.asyncio
async def test_cache_is_public_only_and_ignores_pagination_but_respects_year_and_language():
    request = SearchRequest(query="sky")
    fetch = AsyncMock(
        side_effect=lambda: {"hits": [{"title": "Sky", "source": "tmdb"}]}
    )
    first = await catalog_section("tmdb_movies", request, fetch, "de-DE")
    first["hits"][0].update(in_library=True, id="private")
    page = request.model_copy(update={"page": 2, "media_type": "MOVIES"})
    again = await catalog_section("tmdb_movies", page, fetch, "de-DE")
    assert again["hits"] == [{"title": "Sky", "source": "tmdb"}]
    fetch.assert_awaited_once()
    dated = request.model_copy(update={"year_to": 2020, "year_from": 2020})
    await catalog_section("tmdb_movies", dated, fetch, "de-DE")
    await catalog_section("tmdb_movies", request, fetch, "en-US")
    await catalog_section("tmdb_shows", request, fetch, "de-DE")
    assert fetch.await_count == 4


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "data",
    [
        {"hits": []},
        {"hits": [], "error": "timeout"},
        {"hits": [{"id": "private", "source": "local"}]},
    ],
)
async def test_empty_failed_and_local_sections_are_not_cached(data):
    fetch = AsyncMock(return_value=data)
    for _ in range(2):
        await catalog_section("tmdb_movies", SearchRequest(query="Sky"), fetch)
    assert fetch.await_count == 2


@pytest.mark.asyncio
async def test_first_provider_does_not_wait_for_slow_provider_or_change_final_order():
    service = SearchService(MagicMock())
    service._active_library_types = {"MOVIES", "SHOWS", "GAMES", "BOOKS"}
    service._get_tmdb_client = AsyncMock(return_value=MagicMock(language="en-US"))
    service._get_igdb_client = AsyncMock()
    service._search_openlibrary_books = AsyncMock()
    release = asyncio.Event()
    movie = {"title": "Movie", "type": "movies", "source": "tmdb", "score": 1}
    show = {"title": "Series", "type": "shows", "source": "tmdb", "score": 1}

    async def slow(*_args):
        await release.wait()
        return {"hits": [movie]}

    service._search_tmdb_movies = slow
    service._search_tmdb_shows = AsyncMock(return_value={"hits": [show]})

    async def run(preview):
        return await service.search(
            SearchRequest(query="Test", with_facets=True),
            queue_import=False,
            allowed_libraries=["movies", "series"],
            on_preview=preview,
        )

    stream = _stream_search(run)
    try:
        early = json.loads(await asyncio.wait_for(anext(stream), 1))["preview"]
        assert early["hits"] == [show]
        service._get_igdb_client.assert_not_awaited()
        service._search_openlibrary_books.assert_not_awaited()
        release.set()
        final = json.loads(await asyncio.wait_for(anext(stream), 1))["result"]
        assert final["hits"] == [movie, show]
        assert final["total"] == 2
        assert {facet["key"] for facet in final["facets"]["types"]} == {
            "movies",
            "shows",
        }
    finally:
        release.set()
        await stream.aclose()


@pytest.mark.asyncio
async def test_cancel_after_preview_releases_slow_provider():
    service = SearchService(MagicMock())
    stopped = asyncio.Event()

    async def wait_for_cancel():
        try:
            await asyncio.Event().wait()
        finally:
            stopped.set()

    async def run(preview):
        async def send(hits):
            preview(service._provider_response(SearchRequest(query="test"), hits))
            return True

        fast = AsyncMock(
            return_value={"hits": [{"type": "movies", "title": "Visible"}]}
        )
        await service._collect_provider_results(
            {"fast": fast(), "slow": wait_for_cancel()}, send
        )
        pytest.fail("A cancelled search must not complete")

    stream = _stream_search(run)
    assert "preview" in json.loads(await asyncio.wait_for(anext(stream), 1))
    await stream.aclose()
    assert stopped.is_set()


@pytest.mark.asyncio
async def test_unavailable_section_preserves_the_others_and_reports_incomplete_results():
    service = SearchService(MagicMock())
    hit = {"type": "movies", "title": "Visible"}
    fast = AsyncMock(return_value={"hits": [hit]})
    failed = AsyncMock(side_effect=TimeoutError())
    hits, errors = await service._collect_provider_results(
        {"movies": fast(), "books": failed()}, AsyncMock()
    )
    assert hits == [hit]
    assert errors == ["books"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("payload", "partial"),
    [(None, True), ({"docs": []}, False), ({"error": "failed"}, True)],
)
async def test_book_provider_distinguishes_unavailable_from_no_matches(
    monkeypatch, payload, partial
):
    from streamarr.integrations.openlibrary.provider import OpenLibrary

    lookup = AsyncMock(return_value=payload)
    monkeypatch.setattr(OpenLibrary, "_get_json", lookup)
    service = SearchService(MagicMock())
    service._active_library_types = {"MOVIES", "BOOKS"}
    movie = {"title": "Movie", "type": "movies", "source": "tmdb", "score": 1}
    service._get_tmdb_client = AsyncMock(return_value=MagicMock(language="en-US"))
    service._search_tmdb_movies = AsyncMock(return_value={"hits": [movie]})

    result = await service.search(
        SearchRequest(query="Test"),
        queue_import=False,
        allowed_libraries=["movies", "books"],
    )

    lookup.assert_awaited_once()
    assert result["hits"] == [movie]
    assert result.get("partial", False) is partial
    assert result.get("errors", []) == (["openlibrary_books"] if partial else [])


@pytest.mark.asyncio
@pytest.mark.parametrize("rate_limited", [False, True])
async def test_openlibrary_waits_only_between_attempts(
    monkeypatch, rate_limited, caplog
):
    import httpx

    from streamarr.integrations.openlibrary import provider

    monkeypatch.setattr(provider, "_throttle", AsyncMock())
    monkeypatch.setattr(provider, "_RETRY_MAX_ATTEMPTS", 3)
    sleep = AsyncMock()
    monkeypatch.setattr(provider, "asyncio", MagicMock(sleep=sleep))
    client = provider.OpenLibrary()
    if rate_limited:
        response = httpx.Response(
            429,
            headers={"Retry-After": "2"},
            request=httpx.Request(
                "GET", "https://example.org/search.json?q=private-query"
            ),
        )
        get = AsyncMock(return_value=response)
    else:
        get = AsyncMock(side_effect=httpx.ConnectError("unavailable"))
    monkeypatch.setattr(client.client, "get", get)
    try:
        # Metadata jobs keep their empty default when an upstream is down.
        assert await client.search("private-query") == []
    finally:
        await client.close()

    assert get.await_count == 3
    assert [call.args[0] for call in sleep.await_args_list] == (
        [2, 2] if rate_limited else [0.5, 1]
    )
    assert "private-query" not in caplog.text


@pytest.mark.asyncio
async def test_book_search_backs_off_across_queries_and_recovers(monkeypatch, caplog):
    import httpx

    from streamarr.infrastructure.http import http
    from streamarr.integrations.openlibrary import provider

    clock = MagicMock()
    clock.monotonic.return_value = 40
    monkeypatch.setattr(http, "time", clock)
    monkeypatch.setattr(provider, "_throttle", AsyncMock())
    request = httpx.Request("GET", "https://example.org/search.json?q=private-query")
    unavailable = httpx.ConnectError("refused", request=request)
    restored = httpx.Response(
        200, json={"docs": [{"key": "/works/OL1W", "title": "Found"}]}, request=request
    )
    get = AsyncMock(side_effect=[unavailable, unavailable, restored])
    client = provider.OpenLibrary()
    monkeypatch.setattr(client.client, "get", get)
    try:
        for i in range(3):
            with pytest.raises(httpx.RequestError):
                await client.search(f"private-query-{i}", raise_on_error=True)
        assert get.await_count == 2
        clock.monotonic.return_value += 16
        hits = await client.search("recover", raise_on_error=True)
        assert [hit["title"] for hit in hits] == ["Found"]
        assert get.await_count == 3
        assert "private-query" not in caplog.text
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_interactive_book_lookup_honors_server_retry_after(monkeypatch):
    import httpx

    from streamarr.integrations.openlibrary import provider

    monkeypatch.setattr(provider, "_throttle", AsyncMock())
    monkeypatch.setattr(provider, "_search_retry_at", 0)
    response = httpx.Response(429, headers={"Retry-After": "60"})
    client = provider.OpenLibrary()
    get = AsyncMock(return_value=response)
    monkeypatch.setattr(client.client, "get", get)
    try:
        for query in ("one", "two"):
            with pytest.raises(httpx.RequestError):
                await client.search(query, raise_on_error=True)
        assert get.await_count == 1
    finally:
        await client.close()
