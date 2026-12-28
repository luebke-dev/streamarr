"""The missing-files filter uses the viewer's inventory, before counts and pagination."""

from datetime import datetime
from uuid import uuid4

import pytest

from streamarr.modules.collections.services.list import (
    MEDIA_TYPE_TO_ITEM_TYPE,
    ListService,
)
from streamarr.modules.media.models.media import (
    AvailabilityStatus,
    MediaFile,
    MediaItem,
    MediaType,
)
from streamarr.modules.search.schemas.search import SearchRequest
from streamarr.modules.search.services.local_search import LocalSearchService

pytestmark = pytest.mark.asyncio
PAST = datetime(2010, 1, 1)
FUTURE = datetime(2099, 1, 1)


def item(db, name, kind, parent=None, *, date=PAST, local=False, age=6):
    row = MediaItem(
        guid=uuid4(),
        title=name,
        media_type=kind,
        min_age=age,
        parent_guid=parent.guid if parent else None,
        release_date=date,
        availability_status=AvailabilityStatus.AVAILABLE,
    )
    db.add(row)
    if local:
        db.add(MediaFile(media_item_guid=row.guid, file_path=f"/test/{row.guid}.file"))
    return row


async def favorite(db, user, *rows):
    await db.flush()
    for media in rows:
        kind = MEDIA_TYPE_TO_ITEM_TYPE[media.media_type.value]
        await ListService(db).change_favorite(user.guid, media.guid, kind, True)
    await db.commit()


async def browse(db, user=None, *, allowed=None, max_age=None, **options):
    req = SearchRequest(availability="missing_favorites", with_facets=True, **options)
    return await LocalSearchService(db).browse_local(
        req, user.guid if user else None, max_age=max_age, allowed_libraries=allowed
    )


async def test_visible_released_children_only(db_session, test_user):
    db = db_session
    show = item(db, "Series", MediaType.SHOWS)
    season = item(db, "Season", MediaType.SEASONS, show)
    item(db, "Available", MediaType.EPISODES, season, local=True)
    item(db, "Future", MediaType.EPISODES, season, date=FUTURE)
    item(db, "No air date", MediaType.EPISODES, show, date=None)
    item(db, "Adults only", MediaType.EPISODES, season, age=18)
    await favorite(db, test_user, show)
    assert (await browse(db, test_user, max_age=12))["total"] == 0
    assert (await browse(db, test_user, allowed=["music"]))["total"] == 0
    assert (await browse(db, test_user))["total"] == 1
    episode = item(db, "Another episode", MediaType.EPISODES, season)
    await db.commit()
    result = await browse(db, test_user, max_age=12, media_type="shows")
    assert result["total"] == 1
    assert result["hits"][0]["id"] == str(show.guid)
    assert result["hits"][0]["availability_status"] == "available"
    db.add(MediaFile(media_item_guid=episode.guid, file_path="/other/ep.mkv"))
    await db.commit()
    assert (await browse(db, test_user, max_age=12))["total"] == 0


async def test_albums_without_song_dates_use_album_release(db_session, test_user):
    db = db_session
    artist = item(db, "Artist", MediaType.ARTISTS)
    album = item(db, "Album", MediaType.ALBUMS, artist)
    later = item(db, "Announced", MediaType.ALBUMS, artist, date=FUTURE)
    item(db, "Missing track", MediaType.SONGS, album, date=None)
    item(db, "Present", MediaType.SONGS, album, date=None, local=True)
    item(db, "Unreleased", MediaType.SONGS, later, date=None)
    await favorite(db, test_user, album, artist, later)
    result = await browse(db, test_user, media_type="music")
    assert {row["title"] for row in result["hits"]} == {"Album", "Artist"}
    assert result["total"] == 2


async def test_user_inventory_before_paging_and_facets(
    db_session, test_user, test_superuser
):
    db = db_session
    movies = [item(db, f"Movie {i}", MediaType.MOVIES, local=i == 0) for i in range(5)]
    other = item(db, "Another movie", MediaType.MOVIES)
    upcoming = item(db, "Announced movie", MediaType.MOVIES, date=FUTURE)
    await favorite(db, test_user, *movies, upcoming)
    await favorite(db, test_superuser, other)
    assert (await browse(db))["total"] == 0
    assert (await browse(db, test_superuser))["total"] == 1
    found = set()
    for page in [1, 2]:
        result = await browse(db, test_user, query="Movie", page=page, per_page=2)
        assert result["total"] == 4 and result["total_pages"] == 2
        assert {"key": "movies", "doc_count": 4} in result["facets"]["types"]
        for row in result["hits"]:
            assert row["availability_status"] == "unknown"
            found.add(row["title"])
    assert found == {row.title for row in movies[1:]}
