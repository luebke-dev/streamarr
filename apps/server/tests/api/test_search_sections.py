"""Cross the HTTP, list-visibility and library boundaries with real database rows."""

import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest

from streamarr.modules.collections.models.list import (
    List,
    ListItem,
    ListItemType,
    ListType,
    ListVisibility,
)
from streamarr.modules.collections.services.list import MEDIA_TYPE_TO_ITEM_TYPE
from streamarr.modules.media.models.media import MediaItem, MediaType
from streamarr.modules.search.services.search import SearchService


def _item(title, kind=MediaType.MOVIES, **values):
    return MediaItem(guid=uuid.uuid4(), title=title, media_type=kind, **values)


def _row(db, viewer, *items, source=None, **values):
    row = List(
        guid=uuid.uuid4(),
        name="Row",
        owner_guid=viewer.guid,
        update_source=source,
        list_type=ListType.SYSTEM if source else ListType.USER,
        **values,
    )
    db.add(row)
    for rank, item in enumerate(items):
        db.add(item)
        db.add(
            ListItem(
                list_guid=row.guid,
                item_guid=item.guid,
                item_type=ListItemType(MEDIA_TYPE_TO_ITEM_TYPE[item.media_type.value]),
                order_index=rank,
            )
        )
    return str(row.guid)


async def _search(client, headers, *, path="/api/search/", **filters):
    result = await client.post(
        path, headers={**headers, "Accept": "application/x-ndjson"}, json=filters
    )
    assert result.status_code == 200, result.text
    assert result.headers["content-type"].startswith("application/json")
    data = result.json()
    assert data["source"] == "local"
    return data


async def test_list_search_enforces_access_before_counting_or_paging(
    client,
    db_session,
    test_user,
    test_superuser,
    user_headers,
    admin_headers,
):
    test_user.allowed_libraries = ["movies"]
    test_user.parental_max_age = 12
    first = _item("Zebra", min_age=6)
    last = _item("Ant", min_age=0)
    hidden = _item("Hidden", min_age=18)
    show = _item("Wrong library", MediaType.SHOWS, min_age=6)
    owned = _row(db_session, test_user, hidden, show, first, last)
    public = _row(db_session, test_superuser, last, visibility=ListVisibility.PUBLIC)
    private = _row(db_session, test_superuser, first)
    deleted = _row(db_session, test_user, first, deleted_at=datetime.now(UTC))
    inactive = _row(db_session, test_user, first, is_active=False)
    await db_session.commit()

    page = await _search(
        client, user_headers, list_guid=owned, per_page=1, with_facets=True
    )
    assert [item["title"] for item in page["hits"]] == ["Zebra"]
    assert page["total"] == page["total_pages"] == 2
    assert page["facets"]["types"] == [{"key": "movies", "doc_count": 2}]
    second = await _search(client, user_headers, list_guid=owned, per_page=1, page=2)
    assert [item["title"] for item in second["hits"]] == ["Ant"]
    sorted_page = await _search(
        client, user_headers, list_guid=owned, sort_by="title.keyword", sort_order="asc"
    )
    assert [item["title"] for item in sorted_page["hits"]] == ["Ant", "Zebra"]
    shared = await _search(client, user_headers, list_guid=public)
    assert [item["title"] for item in shared["hits"]] == ["Ant"]
    for guid in (private, deleted, inactive, str(uuid.uuid4())):
        denied = await _search(client, user_headers, list_guid=guid, with_facets=True)
        assert (
            denied["total"] == 0
            and not denied["hits"]
            and not denied["facets"]["types"]
        )
    assert (await _search(client, admin_headers, list_guid=owned))["total"] == 0


async def test_for_you_merges_ranked_sources_per_viewer_without_duplicates(
    client,
    db_session,
    user_headers,
    test_user,
    test_superuser,
):
    now = datetime.now(UTC)
    first, second = _item("Zebra"), _item("Ant")
    series = _item("Orca", MediaType.SHOWS)
    _row(
        db_session,
        test_user,
        first,
        second,
        source="rec:for_you:movies",
        updated_at=now,
    )
    _row(
        db_session,
        test_user,
        series,
        second,
        source="rec:for_you:shows",
        updated_at=now - timedelta(days=1),
    )
    _row(db_session, test_user, _item("Other"), source="rec:top_picks:movies")
    _row(db_session, test_user, _item("Not a match"), source="rec:forXyou:movies")
    _row(
        db_session,
        test_superuser,
        _item("Another user"),
        source="rec:for_you:movies",
        visibility=ListVisibility.PUBLIC,
    )
    await db_session.commit()

    data = await _search(client, user_headers, for_you=True, with_facets=True)
    assert [item["title"] for item in data["hits"]] == ["Zebra", "Orca", "Ant"]
    assert data["total"] == 3
    scoped = await _search(
        client, user_headers, for_you=True, media_type="MOVIES", with_facets=True
    )
    assert scoped["total"] == 2
    assert [item["title"] for item in scoped["hits"]] == ["Zebra", "Ant"]
    assert scoped["facets"]["types"] == [
        {"key": "movies", "doc_count": 2},
        {"key": "shows", "doc_count": 1},
    ]


async def test_row_search_keeps_music_children_in_music_tabs(
    client, db_session, test_user, user_headers
):
    artist = _item("Artist", MediaType.ARTISTS)
    album = _item("Album", MediaType.ALBUMS, parent_guid=artist.guid)
    track = _item("Song", MediaType.SONGS, parent_guid=album.guid)
    db_session.add(artist)
    guid = _row(db_session, test_user, album, track, _item("Film"))
    await db_session.commit()
    data = await _search(
        client, user_headers, list_guid=guid, media_type="MUSIC", with_facets=True
    )
    assert [item["title"] for item in data["hits"]] == ["Album", "Song"]
    assert data["total"] == 2
    assert {"key": "music", "doc_count": 2} in data["facets"]["types"]


async def test_episode_in_a_list_stays_under_shows_without_siblings(
    client,
    db_session,
    user_headers,
    test_user,
):
    series = _item("Series", MediaType.SHOWS)
    episode = _item("Pilot", MediaType.EPISODES, parent_guid=series.guid)
    db_session.add_all(
        [series, _item("Next", MediaType.EPISODES, parent_guid=series.guid)]
    )
    guid = _row(db_session, test_user, episode, _item("Movie"))
    await db_session.commit()
    data = await _search(
        client, user_headers, list_guid=guid, media_type="SHOWS", with_facets=True
    )
    assert [(hit["title"], hit["type"]) for hit in data["hits"]] == [("Pilot", "shows")]
    assert data["total"] == 1
    assert {"key": "shows", "doc_count": 1} in data["facets"]["types"]


async def test_regular_search_never_returns_another_users_private_recommendation(
    db_session,
    test_user,
    test_superuser,
):
    mine = _row(db_session, test_user, _item("Mine"), source="rec:for_you:movies")
    _row(db_session, test_superuser, _item("Private"), source="rec:for_you:movies")
    await db_session.commit()
    service = SearchService(db_session)
    try:
        rows = await service.search_lists("Row", test_user.guid)
        assert [row["guid"] for row in rows] == [mine]
    finally:
        await service.close()


@pytest.mark.parametrize("path", ["/api/search/", "/api/search/local"])
async def test_text_inside_rows_is_scoped_without_provider_or_unrelated_lists(
    path,
    client,
    db_session,
    user_headers,
    test_user,
):
    item = _item("Match", extra_data={"videos": [{"key": "vid", "site": "YouTube"}]})
    db_session.add(_item("Match outside row"))
    guid = _row(
        db_session, test_user, item, _item("Other"), source="rec:for_you:movies"
    )
    await db_session.commit()
    with (
        patch.object(SearchService, "search") as provider,
        patch.object(SearchService, "search_lists") as lists,
    ):
        for scope in ({"list_guid": guid}, {"for_you": True}, {"has_trailer": True}):
            data = await _search(
                client, user_headers, path=path, query="Match", **scope
            )
            assert [hit["title"] for hit in data["hits"]] == ["Match"]
        provider.assert_not_called()
        lists.assert_not_called()


async def test_trailer_search_and_row_share_validation_before_pagination(
    client,
    db_session,
    user_headers,
    test_user,
):
    test_user.parental_max_age = 12
    valid = {"url": "https://example.test/clip"}
    db_session.add_all(
        [
            _item("Clip A", min_age=6, extra_data={"trailers": [valid, valid]}),
            _item(
                "Clip B",
                min_age=6,
                extra_data={"videos": [{"type": "making of", **valid}]},
            ),
            _item(
                "Clip C", min_age=6, extra_data={"videos": [{"type": 42, **valid}, {}]}
            ),
            _item("Clip D", min_age=6, extra_data={"remote_trailers": [valid]}),
            _item(
                "Clip E",
                min_age=6,
                extra_data={
                    "video_provider_results": [{"site": "YouTube", "key": "key"}]
                },
            ),
            _item("Clip F", min_age=18, extra_data={"videos": [valid]}),
            _item("Clip G", MediaType.SHOWS, min_age=6, extra_data={"videos": [valid]}),
            _item(
                "Other", min_age=6, description="Clip", extra_data={"videos": [valid]}
            ),
        ]
    )
    await db_session.commit()
    filters = {
        "has_trailer": True,
        "media_type": "MOVIES",
        "query": "Clip",
        "per_page": 2,
    }
    first = await _search(client, user_headers, **filters, with_facets=True)
    second = await _search(client, user_headers, **filters, page=2)
    assert first["total"] == second["total"] == 3
    assert first["total_pages"] == 2
    assert first["facets"]["types"] == [
        {"key": "movies", "doc_count": 3},
        {"key": "shows", "doc_count": 1},
    ]
    row = await client.get(
        "/api/trailers",
        params={"media_type": "MOVIES", "search_term": "Clip"},
        headers=user_headers,
    )
    assert row.status_code == 200
    titles = [item["title"] for item in first["hits"] + second["hits"]]
    assert set(titles) == {"Clip A", "Clip D", "Clip E"}
    assert titles == [entry["media_item"]["title"] for entry in row.json()["items"]]
