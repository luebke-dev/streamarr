"""A series is informational. Only explicit, authorized navigation imports one movie."""

from datetime import UTC, datetime
from unittest.mock import AsyncMock, call
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from streamarr.integrations.tmdb import provider
from streamarr.modules.acquisition import tasks
from streamarr.modules.libraries.models.library import Library
from streamarr.modules.media.models.media import MediaExternalId, MediaItem, MediaType
from streamarr.modules.media.services import movie_collection
from streamarr.modules.search.services.search import SearchService
from tests.metadata.tmdb_stub import tmdb_stub

pytestmark = pytest.mark.asyncio

SERIES = {"id": 812, "name": "Die Filmreihe"}
TMDB = {
    **SERIES,
    "parts": [
        {"id": 22, "title": "Original", "release_date": "2021-08-01"},
        {
            "id": 21,
            "title": "First",
            "release_date": "2011-01-03",
            "poster_path": "/a.jpg",
        },
        {
            "id": 23,
            "title": "Third",
            "release_date": "2023-08-11",
            "poster_path": "/third.jpg",
        },
        {
            "id": 24,
            "title": "Future",
            "release_date": "",
            "poster_path": "https://invalid.invalid/x",
        },
        {"id": 24, "original_title": "Future", "release_date": "not a date"},
        {"id": 25, "adult": True, "title": "Adult"},
        {"id": True, "title": "Invalid"},
        {"id": 27, "title": "A show", "media_type": "tv"},
        None,
    ],
}


@pytest.fixture
def tmdb(monkeypatch):
    async def request(endpoint):
        return {
            "movie/22": {"id": 22, "belongs_to_collection": SERIES},
            "collection/812": TMDB,
        }[endpoint]

    monkeypatch.setattr(provider, "_collections", provider.CatalogCache())
    stub = AsyncMock(side_effect=request)
    monkeypatch.setattr(provider.TMDB, "_request", stub)
    monkeypatch.setattr(
        movie_collection, "get_tmdb_api_key", AsyncMock(return_value="test")
    )
    return stub


def register(db, key, title, *, kind=MediaType.MOVIES, min_age=6, data=None):
    item = MediaItem(
        guid=uuid4(), media_type=kind, title=title, min_age=min_age, extra_data=data
    )
    db.add(MediaExternalId(media_item=item, provider="tmdb", external_id=str(key)))
    return item


async def test_series_uses_tmdb_even_before_a_full_refresh(
    client, user_headers, test_user, db_session, tmdb
):
    test_user.ui_language = "de-DE"
    first = register(db_session, 21, "Erster Teil")
    anchor = register(db_session, 22, "Zweiter Teil")
    register(db_session, 23, "Unrelated series", kind=MediaType.SHOWS)
    await db_session.commit()
    url = f"/api/media/{anchor.guid}/collection"
    response = await client.get(url, headers=user_headers)
    assert response.status_code == 200, response.text
    parts = response.json()["parts"]
    assert response.json()["name"] == SERIES["name"]
    assert [row["title"] for row in parts] == [
        "Erster Teil",
        "Zweiter Teil",
        "Third",
        "Future",
    ]
    assert [row["guid"] for row in parts[:2]] == [str(first.guid), str(anchor.guid)]
    assert parts[0]["poster_path"] == "/a.jpg"
    assert parts[0]["release_date"].startswith("2011-01-03")
    assert "guid" not in parts[2] and parts[2]["tmdb_id"] == 23
    assert parts[2]["availability_status"] == "unknown"
    assert parts[3]["release_date"] is None and parts[3]["poster_path"] is None
    assert await db_session.scalar(select(func.count()).select_from(MediaItem)) == 3
    assert (await client.get(url, headers=user_headers)).json() == response.json()
    assert tmdb.await_args_list == [call("movie/22"), call("collection/812")]

    test_user.ui_language = "en-US"
    await db_session.commit()
    await client.get(url, headers=user_headers)
    assert tmdb.await_count == 4


async def test_resolve_only_an_explicit_member_and_reuse_search_import(
    client, user_headers, db_session, tmdb, monkeypatch
):
    anchor = register(db_session, 22, "Second", data={"belongs_to_collection": SERIES})
    await db_session.commit()
    url = f"/api/media/{anchor.guid}/collection"
    resolve = AsyncMock(return_value=None)
    monkeypatch.setattr(SearchService, "get_or_import_item", resolve)
    for key in [0, 25, 27, 999]:
        response = await client.post(f"{url}/{key}/resolve", headers=user_headers)
        assert response.status_code == 404, response.text
    resolve.assert_not_awaited()
    assert tmdb.await_args_list == [call("collection/812")]
    target = register(db_session, 23, "Third")
    await db_session.commit()
    resolve.return_value = {"guid": str(target.guid)}
    response = await client.post(f"{url}/23/resolve", headers=user_headers)
    assert response.status_code == 200, response.text
    assert response.json() == {"guid": str(target.guid)}
    resolve.assert_awaited_once_with(media_type_str="MOVIES", tmdb_id=23)


async def test_selected_missing_part_becomes_one_detail_page_without_downloading(
    client, user_headers, db_session, tmdb, monkeypatch
):
    anchor = register(db_session, 22, "Second")
    now = datetime.now(UTC)
    db_session.add(
        Library(
            name="Films",
            type="MOVIES",
            plugin_id="tmdb",
            path="/test/movies",
            created_at=now,
            updated_at=now,
        )
    )
    await db_session.commit()
    provider_stub = tmdb_stub()
    provider_stub.get_movie_details.return_value = {
        "id": 23,
        "title": "Third",
        "belongs_to_collection": SERIES,
        "original_language": "en",
        "release_date": "2023-08-11",
    }
    monkeypatch.setattr(
        SearchService, "_get_tmdb_client", AsyncMock(return_value=provider_stub)
    )
    download = AsyncMock()
    monkeypatch.setattr(tasks.auto_download_media_item, "kiq", download)
    url = f"/api/media/{anchor.guid}/collection"
    first = await client.post(f"{url}/23/resolve", headers=user_headers)
    assert first.status_code == 200, first.text
    guid = first.json()["guid"]
    again = await client.post(f"{url}/23/resolve", headers=user_headers)
    assert again.json() == first.json()
    detail = await client.get(f"/api/media/{guid}", headers=user_headers)
    assert detail.status_code == 200, detail.text
    assert detail.json()["title"] == "Third"
    assert detail.json()["extra_data"]["belongs_to_collection"] == SERIES
    linked = (await client.get(url, headers=user_headers)).json()["parts"]
    assert [row.get("guid") for row in linked if row["title"] == "Third"] == [guid]
    assert await db_session.scalar(select(func.count()).select_from(MediaItem)) == 2
    assert tmdb.await_count == 2
    provider_stub.get_movie_details.assert_awaited_once()
    download.assert_not_awaited()


async def test_hidden_and_unrated_parts_do_not_bypass_parental_policy(
    client, user_headers, db_session, test_user, tmdb, monkeypatch
):
    test_user.parental_max_age = 12
    anchor = register(db_session, 22, "Second")
    register(db_session, 21, "Not visible", min_age=16)
    await db_session.commit()
    url = f"/api/media/{anchor.guid}/collection"
    result = await client.get(url, headers=user_headers)
    assert tmdb.await_count == 2
    assert [row["title"] for row in result.json()["parts"]] == ["Second"]
    resolve = AsyncMock()
    monkeypatch.setattr(SearchService, "get_or_import_item", resolve)
    for key in [21, 23]:
        assert (
            await client.post(f"{url}/{key}/resolve", headers=user_headers)
        ).status_code == 404
    resolve.assert_not_awaited()


@pytest.mark.parametrize(
    "failure",
    [
        TimeoutError,
        {"id": 812, "parts": [{"id": 9, "title": "Wrong"}]},
        {"id": 1, "parts": TMDB["parts"]},
    ],
)
async def test_unavailable_or_mismatched_provider_keeps_local_series(
    client, user_headers, db_session, tmdb, failure
):
    anchor = register(
        db_session, 22, "Selected", data={"belongs_to_collection": SERIES}
    )
    register(db_session, 90, "Other", data={"belongs_to_collection": SERIES})
    await db_session.commit()
    tmdb.side_effect = [failure]
    response = await client.get(
        f"/api/media/{anchor.guid}/collection", headers=user_headers
    )
    assert response.status_code == 200, response.text
    assert [row["title"] for row in response.json()["parts"]] == ["Other", "Selected"]
