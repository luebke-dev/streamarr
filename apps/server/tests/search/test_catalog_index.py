"""Cross-library contracts for the local search catalog."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest

from streamarr.infrastructure.search.catalog import catalog_document, catalog_kinds
from streamarr.infrastructure.search.elasticsearch import ElasticsearchService
from streamarr.modules.media.models.media import (
    INDEXED_MEDIA_TYPES,
    MediaItem,
    MediaType,
)
from streamarr.modules.search.schemas.search import SearchRequest, SearchType
from streamarr.modules.search.services import search
from streamarr.modules.search.services.local_search import LocalSearchService
from streamarr.modules.search.services.reindex import catalog_pages

pytestmark = pytest.mark.asyncio


def _candidate(item: MediaItem, category: str, score: float = 1.0) -> dict:
    return {"guid": str(item.guid), "type": category, "score": score}


@pytest.mark.parametrize(
    ("tab", "kinds"),
    [
        ("movies", {"MOVIES"}),
        ("shows", {"SHOWS", "SEASONS", "EPISODES"}),
        ("games", {"GAMES"}),
        ("music", {"ARTISTS", "ALBUMS", "SONGS"}),
        ("books", {"AUTHORS", "BOOKS", "AUDIOBOOK_CHAPTERS"}),
    ],
)
async def test_every_category_filters_before_pagination(tab, kinds):
    es = ElasticsearchService()
    es.client = AsyncMock()
    es.client.search.return_value = {"hits": {"total": {"value": 0}, "hits": []}}
    request = SearchRequest(
        query="Example", search_type=SearchType(tab), page=3, per_page=20
    )
    await es.search_all(request)
    body = es.client.search.await_args.kwargs["body"]
    assert set(body["query"]["bool"]["filter"][0]["terms"]["media_type"]) == kinds
    assert (body["from"], body["size"]) == (40, 20)


async def test_catalog_only_indexes_active_kinds_and_respects_library_access():
    es = ElasticsearchService()
    es.client = AsyncMock()
    es.client.search.return_value = {"hits": {"total": {"value": 0}, "hits": []}}
    request = SearchRequest(query="Example")
    assert set(catalog_kinds(request)) == set(INDEXED_MEDIA_TYPES)
    assert {"PHOTOS", "HOME_VIDEOS"}.isdisjoint(INDEXED_MEDIA_TYPES)
    await es.search_all(request, allowed_libraries=[])
    es.client.search.assert_not_awaited()
    await es.search_all(request, allowed_libraries=["series", "games"])
    body = es.client.search.await_args.kwargs["body"]
    assert set(body["query"]["bool"]["filter"][0]["terms"]["media_type"]) == {
        "SHOWS",
        "SEASONS",
        "EPISODES",
        "GAMES",
    }
    assert catalog_kinds(SearchRequest(query="X", media_type="SONGS")) == (
        MediaType.SONGS,
    )
    assert not catalog_kinds(
        SearchRequest(query="X", media_type="GAMES", search_type=SearchType.BOOKS)
    )


async def test_delta_loads_episode_context_without_parent_updates(db_session):
    old = datetime.now(UTC) - timedelta(days=1)
    show = MediaItem(media_type=MediaType.SHOWS, title="Example", updated_at=old)
    season = MediaItem(
        media_type=MediaType.SEASONS,
        title="Season",
        parent=show,
        sequence_number=2,
        updated_at=old,
    )
    episode = MediaItem(
        media_type=MediaType.EPISODES,
        title="Chapter",
        parent=season,
        sequence_number=5,
        extra_data={"private": "do-not-index"},
    )
    db_session.add_all([show, season, episode])
    await db_session.commit()
    db_session.expunge_all()
    pages = [
        rows
        async for rows in catalog_pages(
            db_session, updated_since=old + timedelta(hours=1)
        )
    ]
    assert len(pages) == 1
    [loaded] = pages[0]
    db_session.expunge_all()
    doc = catalog_document(loaded)
    assert doc["id"] == str(episode.guid) and doc["group_id"] == str(show.guid)
    assert doc["context"] == ["Season", "Example", "S02E05"]
    assert "do-not-index" not in repr(doc)
    assert not db_session.in_transaction()


async def test_indexed_cards_resolve_current_rows_in_rank_order(db_session):
    movie = MediaItem(media_type=MediaType.MOVIES, title="Updated title")
    second = MediaItem(media_type=MediaType.MOVIES, title="Second")
    game = MediaItem(media_type=MediaType.GAMES, title="Restricted")
    db_session.add_all([movie, game, second])
    await db_session.flush()
    candidates = [
        {"guid": str(uuid.uuid4()), "type": "movies", "score": 99},
        _candidate(game, "games", 90),
        _candidate(game, "movies", 89),
        {**_candidate(second, "movies", 8), "title": "Stale title"},
        _candidate(movie, "movies", 5),
        _candidate(second, "movies", 3),
    ]
    cards = await LocalSearchService(db_session).index_cards(
        SearchRequest(query="test"), candidates, ["movies"]
    )
    assert [(card["title"], card["score"]) for card in cards] == [
        ("Second", 8),
        ("Updated title", 5),
    ]


async def test_igdb_outage_never_returns_same_named_movie(db_session, monkeypatch):
    movie = MediaItem(media_type=MediaType.MOVIES, title="Comet")
    game = MediaItem(media_type=MediaType.GAMES, title="Comet")
    db_session.add_all([movie, game])
    await db_session.commit()
    indexed = ElasticsearchService()
    indexed.client = AsyncMock()
    indexed.client.search.return_value = {
        "hits": {
            "total": {"value": 2},
            "hits": [
                {"_source": {"id": str(movie.guid), "type": "movies"}, "_score": 92},
                {"_source": {"id": str(game.guid), "type": "games"}, "_score": 19},
            ],
        }
    }
    monkeypatch.setattr(search, "elasticsearch_service", indexed)
    service = search.SearchService(db_session)
    service._active_library_types = {"MOVIES", "GAMES"}
    monkeypatch.setattr(service, "_get_igdb_client", AsyncMock(return_value=None))
    request = SearchRequest(query="Comet", search_type=SearchType.GAMES)
    result = await service.search(request, queue_import=False)
    assert result["total"] == 1
    assert [card["id"] for card in result["hits"]] == [str(game.guid)]
    assert result["provider"] == "elasticsearch"
    indexed.client = None
    local = await service.search(request, queue_import=False)
    assert [card["id"] for card in local["hits"]] == [str(game.guid)]


@pytest.mark.parametrize(
    "kind",
    [
        MediaType.SEASONS,
        MediaType.EPISODES,
        MediaType.AUDIOBOOK_CHAPTERS,
        MediaType.BOOKS,
    ],
)
async def test_nested_target_falls_back_to_only_its_own_type(
    db_session, monkeypatch, kind
):
    other = MediaItem(media_type=MediaType.MOVIES, title="Unique fixture")
    parent = MediaItem(
        media_type=MediaType.AUTHORS
        if kind == MediaType.BOOKS
        else MediaType.BOOKS
        if kind == MediaType.AUDIOBOOK_CHAPTERS
        else MediaType.SHOWS,
        title="Parent",
    )
    target = MediaItem(media_type=kind, title="Unique fixture", parent=parent)
    db_session.add_all([target, other])
    await db_session.commit()
    monkeypatch.setattr(search, "elasticsearch_service", ElasticsearchService())
    found = await search.SearchService(db_session).browse_local(
        SearchRequest(query="Unique fixture", media_type=kind.value)
    )
    assert found["provider"] == "database"
    assert [row["id"] for row in found["hits"]] == [str(target.guid)]


async def test_mismatched_search_type_never_widens_a_query(db_session, monkeypatch):
    item = MediaItem(media_type=MediaType.GAMES, title="Comet")
    db_session.add(item)
    await db_session.commit()
    request = SearchRequest(query="Comet", media_type="GAMES", search_type="shows")
    svc = search.SearchService(db_session)
    monkeypatch.setattr(svc, "_search_provider", AsyncMock())
    assert (await svc.search(request))["hits"] == []
    svc._search_provider.assert_not_awaited()
    assert (await svc.browse_local(request))["hits"] == []


async def test_only_igdb_aliases_are_searchable_in_game_extras(db_session):
    game = MediaItem(
        media_type=MediaType.GAMES,
        title="Story",
        extra_data={
            "igdb_search_names": "Legends\nDeluxe",
            "executable": "/private/games/test.exe",
        },
    )
    db_session.add(game)
    await db_session.commit()
    db_session.expunge_all()
    [page] = [
        items async for items in catalog_pages(db_session, kinds=(MediaType.GAMES,))
    ]
    db_session.expunge_all()
    doc = catalog_document(page[0])
    assert doc["context"] == ["Legends", "Deluxe"]
    assert "/private" not in repr(doc)


async def test_local_preview_uses_index_but_restrictions_and_filters_stay_in_sql(
    db_session, monkeypatch
):
    svc = search.SearchService(db_session)
    svc._active_library_types = {"GAMES"}
    indexed = ElasticsearchService()
    indexed.client = AsyncMock()
    monkeypatch.setattr(search, "elasticsearch_service", indexed)
    find = AsyncMock(return_value={"hits": [{"title": "Game"}], "total": 1})
    monkeypatch.setattr(svc, "_search_local", find)
    request = SearchRequest(query="Comet")
    assert (await svc.browse_local(request, allowed_libraries=["movies", "games"]))[
        "total"
    ] == 1
    find.assert_awaited_once_with(request, ["games"])
    for filtered, age in [
        (request, 0),
        (request, 12),
        (request.model_copy(update={"has_poster": True}), None),
        (request.model_copy(update={"with_facets": True}), None),
    ]:
        actual = await svc.browse_local(filtered, max_age=age)
        assert actual["provider"] == "database"
    assert find.await_count == 1


@pytest.mark.parametrize(
    ("stats", "expected"),
    [
        ({"count": 3, "sum": 28}, 73),
        ({"count": 0, "sum": 0}, 98),
        ({"count": 10000, "sum": 20000}, 71),
    ],
)
async def test_grouped_search_counts_only_matching_titles(stats, expected):
    es = ElasticsearchService()
    es.client = AsyncMock()
    es.client.search.return_value = {
        "hits": {
            "total": {"value": 98 if stats["count"] < 10000 else 20007},
            "hits": [],
        },
        "aggregations": {"repeats": stats, "groups": {"value": 71}},
    }
    result = await es.search_all(SearchRequest(query="Collection", per_page=8))
    assert result["total"] == expected
    assert result["total_pages"] == (expected + 7) // 8
    assert es.client.search.await_args.kwargs["body"]["collapse"] == {
        "field": "group_id"
    }


async def test_regional_rom_points_to_the_game_not_an_independent_card(
    db_session, monkeypatch
):
    game = MediaItem(media_type=MediaType.GAMES, title="Main title")
    rom = MediaItem(media_type=MediaType.GAMES, title="Other region", parent=game)
    db_session.add_all([game, rom])
    await db_session.commit()
    doc = catalog_document(rom)
    assert doc["id"] == str(rom.guid)
    assert doc["group_id"] == str(game.guid)
    es = ElasticsearchService()
    es.client = AsyncMock()
    es.client.search.return_value = {
        "hits": {"total": {"value": 1}, "hits": [{"_source": doc, "_score": 4}]}
    }
    monkeypatch.setattr(search, "elasticsearch_service", es)
    service = search.SearchService(db_session)
    service._active_library_types = {"GAMES"}
    page = await service.browse_local(
        SearchRequest(query="Other region", search_type=SearchType.GAMES)
    )
    assert [(h["title"], h["id"]) for h in page["hits"]] == [
        ("Main title", str(game.guid))
    ]


async def test_local_episode_identity_is_not_rewritten_as_a_series(
    db_session, monkeypatch
):
    service = search.SearchService(db_session)
    lookup = AsyncMock()
    monkeypatch.setattr(service, "_library_status_lookup", lookup)
    hit = {
        "id": str(uuid.uuid4()),
        "source": "local",
        "type": "shows",
        "media_type": "EPISODES",
        "tmdb_id": 25,
    }
    [card] = await service.enrich_with_library_status([hit.copy()])
    assert card == hit
    lookup.assert_not_awaited()
