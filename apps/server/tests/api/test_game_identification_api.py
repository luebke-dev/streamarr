"""Resolve a game via the existing admin-only media identification API."""

from unittest.mock import AsyncMock

import pytest

from streamarr.integrations.igdb import catalog
from streamarr.integrations.igdb.provider import IGDB
from streamarr.modules.media.models.media import MediaType
from streamarr.modules.media.services.media import MediaService
from streamarr.modules.metadata.jobs import game_identification as job

pytestmark = pytest.mark.asyncio

GAME = {
    "id": 987,
    "name": "Example Seven",
    "slug": "example-seven",
    "platforms": [{"name": "Super Nintendo"}],
    "first_release_date": 946684800,
    "storyline": "A game with a story.",
    "cover": {"image_id": "cover987"},
}


async def test_manual_igdb_link_goes_through_canonical_import(
    client, db_session, admin_headers, user_headers, monkeypatch
):
    games = MediaService(db_session)
    item = await games.create_media_item(
        MediaType.GAMES, "Example 7", extra_data={"coordinator": {"profile": "retro"}}
    )
    second = await games.create_media_item(MediaType.GAMES, "Second")
    api = f"/api/media/{item.guid}/metadata/identify"
    lookup = AsyncMock(return_value=[GAME])
    details = AsyncMock(return_value={987: GAME})
    provider = AsyncMock(spec=IGDB)
    provider.search = lookup
    monkeypatch.setattr(catalog, "game_details", details)
    monkeypatch.setattr(job, "configured_igdb", AsyncMock(return_value=provider))

    params = {"provider": "igdb", "query": "Example"}
    link = {"provider": "igdb", "provider_id": "987"}
    assert (
        await client.get(f"{api}/live", params=params, headers=user_headers)
    ).status_code == 403
    assert (await client.put(api, json=link, headers=user_headers)).status_code == 403
    lookup.assert_not_awaited()
    details.assert_not_awaited()
    results = await client.get(f"{api}/live", params=params, headers=admin_headers)
    assert results.status_code == 200
    (candidate,) = results.json()["items"]
    assert candidate["platforms"] == ["Super Nintendo"]
    assert candidate["release_date"].startswith("2000-01-01")
    assert candidate["description"] == GAME["storyline"]
    assert "cover987" in candidate["poster_path"]
    response = await client.put(api, json=link, headers=admin_headers)
    assert response.status_code == 200
    details.assert_awaited_once()
    stored = await games.get_by_external_id("igdb", "987", MediaType.GAMES)
    await db_session.refresh(stored)
    assert stored.guid == item.guid and stored.title == "Example 7"
    assert stored.description == GAME["storyline"]
    assert stored.extra_data["coordinator"]["profile"] == "retro"
    result = await client.get(f"/api/media/{item.guid}", headers=admin_headers)
    assert result.status_code == 200
    assert result.json()["external_links"][0]["url"].endswith("/games/example-seven")

    conflict = await client.put(
        f"/api/media/{second.guid}/metadata/identify", json=link, headers=admin_headers
    )
    assert conflict.status_code == 409
    await db_session.refresh(second)
    assert second.description is None


async def test_manual_igdb_link_validates_id_and_kind(
    client, db_session, admin_headers, monkeypatch
):
    item = await MediaService(db_session).create_media_item(MediaType.GAMES, "Unknown")
    movie = await MediaService(db_session).create_media_item(MediaType.MOVIES, "Movie")
    lookup = AsyncMock(return_value=None)
    monkeypatch.setattr(job, "configured_igdb", lookup)

    async def apply(media, number):
        response = await client.put(
            f"/api/media/{media.guid}/metadata/identify",
            json={"provider": "igdb", "provider_id": number},
            headers=admin_headers,
        )
        return response.status_code

    assert await apply(item, "987;") == 422
    assert await apply(movie, "987") == 400
    lookup.assert_not_awaited()
    assert await apply(item, "987") == 503
    response = await client.get(
        f"/api/media/{item.guid}/metadata/identify/live?provider=igdb",
        headers=admin_headers,
    )
    assert response.status_code == 503
    lookup.return_value = AsyncMock()
    monkeypatch.setattr(catalog, "game_details", AsyncMock(return_value={}))
    assert await apply(item, "987") == 404
