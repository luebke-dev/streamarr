"""An edition can be selected without merging the games, files or permissions."""

from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from streamarr.integrations.igdb import catalog
from streamarr.integrations.igdb.provider import IGDB, game_edition_data
from streamarr.modules.gaming.services.game_editions import game_editions
from streamarr.modules.libraries.services.catalog_availability import browse_sources
from streamarr.modules.media.models.media import (
    AvailabilityStatus,
    MediaItem,
    MediaType,
)
from streamarr.modules.metadata.jobs.game_identification import apply_links
from streamarr.modules.metadata.services.game_match import LocalGame, resolve
from streamarr.modules.search.schemas.search import SearchRequest, SearchType
from streamarr.modules.search.services.search import SearchService

MAIN = {
    "id": 40,
    "name": "North Star IV",
    "game_type": 0,
    "platforms": [6],
    "alternative_names": [{"name": "NS4"}, {"name": "NS IV"}],
}
EDITION = {
    "id": 54,
    "name": "North Star IV: Remixed",
    "game_type": 10,
    "platforms": [6],
    "parent_game": MAIN,
    "bundles": [95],
    "alternative_names": [{"name": "Northern Lights"}],
}


@pytest.mark.asyncio
async def test_exact_pc_edition_wins_only_over_its_own_bundle(monkeypatch):
    item = LocalGame(uuid4(), EDITION["name"], None, frozenset(["pc"]), None)
    lookup = AsyncMock(return_value=[dict(EDITION, id=95, game_type=3), EDITION])
    monkeypatch.setattr(catalog, "title_candidates", lookup)
    links, _ = await resolve(AsyncMock(spec=IGDB), [item], set())
    assert [m.igdb_id for m in links] == [54]
    lookup.return_value = [dict(EDITION, id=999, game_type=3), EDITION]
    links, report = await resolve(AsyncMock(spec=IGDB), [item], set())
    assert not links and report["ambiguous"] == 1


@pytest.mark.parametrize("kind", [1, 2, 3, 5, 6, 8, 9, 11])
def test_related_game_is_not_automatically_an_edition(kind):
    assert "igdb_edition_of" not in game_edition_data(dict(EDITION, game_type=kind))
    assert "igdb_edition_of" not in game_edition_data(dict(MAIN, parent_game=MAIN))
    assert game_edition_data(dict(MAIN, version_parent=36))["igdb_edition_of"] == "36"


async def linked(db):
    base = MediaItem(
        title=MAIN["name"],
        media_type=MediaType.GAMES,
        availability_status=AvailabilityStatus.UNKNOWN,
        min_age=6,
    )
    child = MediaItem(
        title=EDITION["name"],
        media_type=MediaType.GAMES,
        availability_status=AvailabilityStatus.AVAILABLE,
        min_age=16,
        extra_data={"coordinator": {"profile": "local-installed"}},
    )
    db.add_all([base, child])
    await db.flush()
    assert await apply_links(db, {base.guid: MAIN, child.guid: EDITION}) == {
        base.guid,
        child.guid,
    }
    await db.commit()
    await db.refresh(child, ["external_ids"])
    return base, child


@pytest.mark.asyncio
async def test_search_child_names_and_parent_aliases_before_pagination(
    db_session, client, admin_headers
):
    base, child = await linked(db_session)
    service = SearchService(db_session)
    for term in ("NS4", "ns iv", "Northern lights", "Remixed", "North Star", ""):
        result = await service.browse_local(
            SearchRequest(
                query=term,
                media_type="GAMES",
                with_facets=True,
                per_page=1,
            )
        )
        assert result["total"] == 1
        assert {"key": "games", "doc_count": 1} in result["facets"]["types"]
        assert result["hits"][0]["id"] == str(child.guid)
        assert result["hits"][0]["title"] == base.title
    for target in (base, child):
        response = await client.get(f"/api/media/{target.guid}", headers=admin_headers)
        assert response.status_code == 200
        assert response.json()["game_editions"] == [
            {"guid": str(game.guid), "title": game.title, "installed": game is child}
            for game in (child, base)
        ]
    grouped = await game_editions(db_session, 12)
    assert grouped.choices(base.guid) == []
    no_access = await service.browse_local(
        SearchRequest(query="Northern Lights", media_type="GAMES"), max_age=12
    )
    assert no_access["hits"] == []
    allowed = await service.browse_local(
        SearchRequest(query="NS4", media_type="GAMES"), max_age=12
    )
    assert [h["id"] for h in allowed["hits"]] == [str(base.guid)]
    assert child.extra_data["coordinator"]["profile"] == "local-installed"
    assert child.parent_guid is None


@pytest.mark.asyncio
async def test_browse_reserves_siblings_and_uses_install_without_a_base_download(
    db_session,
):
    from sqlalchemy import select

    base, child = await linked(db_session)
    sources = (await browse_sources(db_session, None, "GAMES")).grouped(db_session)
    ids = select(MediaItem.guid).where(sources.condition())
    assert list(await db_session.scalars(ids)) == [child.guid]
    assert not await db_session.scalar(
        ids.where(sources.excluding(db_session, {base.guid}).condition())
    )
    assert not await db_session.scalar(
        ids.where(sources.excluding(db_session, {child.guid}).condition())
    )


@pytest.mark.asyncio
async def test_provider_keeps_one_card_but_discovers_child_ids_and_skips_bundle(
    db_session,
):
    base, child = await linked(db_session)
    service = SearchService(db_session)
    local = await service._installed_games("NS4")
    rows = [
        {"id": 95, "name": EDITION["name"], "game_type": 3},
        {**MAIN, "expanded_games": [{"id": 54, "bundles": [95]}, {"id": 88}]},
        EDITION,
        {"id": 89, "name": "North Star V", "game_type": 0},
    ]
    hits = service._merge_games(
        local, [service._transform_igdb_game(row, i) for i, row in enumerate(rows)]
    )
    assert [h["title"] for h in hits] == [base.title, "North Star V"]
    assert hits[0]["id"] == str(child.guid)
    assert set(hits[0]["edition_ids"]) == {40, 54, 88}
    service._active_library_types = {"GAMES"}
    service._dispatch_pending = AsyncMock()
    await service._queue_imports(hits, SearchType.GAMES)
    assert set(service._dispatch_pending.await_args.args[0]) == {
        (SearchType.GAMES, 88),
        (SearchType.GAMES, 89),
    }


@pytest.mark.asyncio
async def test_nested_editions_match_one_root_locally_and_from_provider(db_session):
    base, child = await linked(db_session)
    final = MediaItem(
        title="North Star IV: Ultimate",
        media_type=MediaType.GAMES,
        min_age=16,
    )
    db_session.add(final)
    await db_session.flush()
    metadata = dict(EDITION, id=72, name=final.title, parent_game=EDITION)
    await apply_links(db_session, {final.guid: metadata})
    await db_session.commit()
    editions = await game_editions(db_session, None)
    for guid in (base.guid, child.guid, final.guid):
        assert editions.related({guid}) == {base.guid, child.guid, final.guid}
        assert editions.choices(guid)[0]["guid"] == child.guid
    assert editions.folded() == {base.guid, final.guid}
    assert editions.matching("Ultimate") == {child.guid}
    service = SearchService(db_session)
    results = await service.browse_local(
        SearchRequest(query="Ultimate", media_type="GAMES")
    )
    assert [row["id"] for row in results["hits"]] == [str(child.guid)]
    hits = service._merge_games(
        [],
        [
            service._transform_igdb_game(row, i)
            for i, row in enumerate((metadata, EDITION, MAIN))
        ],
    )
    assert len(hits) == 1
    assert hits[0]["igdb_group"] == "40"
    assert hits[0]["title"] == base.title
    assert set(hits[0]["edition_ids"]) == {40, 54, 72}


def test_cyclic_edition_metadata_does_not_hide_unrelated_games():
    from streamarr.modules.gaming.services.game_editions import edition_root

    assert edition_root("1", {"1": "2", "2": "1"}) == "1"
    assert edition_root("2", {"1": "2", "2": "1"}) == "2"
