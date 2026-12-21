"""Music is one search facet, but a result still has its proper kind and id."""

from unittest.mock import AsyncMock

import pytest

from streamarr.modules.media.models.media import (
    AvailabilityStatus,
    MediaItem,
    MediaType,
)
from streamarr.modules.search.schemas.search import (
    SearchHit,
    SearchRequest,
    SearchResponse,
    SearchType,
)
from streamarr.modules.search.services.search import SearchService


async def seed(db):
    artist = MediaItem(title="Echo", media_type=MediaType.ARTISTS)
    album = MediaItem(title="Echo Live", media_type=MediaType.ALBUMS, parent=artist)
    song = MediaItem(title="Echo Chamber", media_type=MediaType.SONGS, parent=album)
    for item in (artist, album, song):
        item.availability_status = AvailabilityStatus.AVAILABLE
    db.add_all(
        [
            artist,
            album,
            song,
            MediaItem(
                title="Echo After Dark",
                media_type=MediaType.SONGS,
                parent=album,
                min_age=18,
            ),
            MediaItem(title="Echo", media_type=MediaType.EPISODES),
        ]
    )
    await db.flush()
    return artist, album, song


@pytest.mark.asyncio
async def test_music_with_no_provider_and_artist_album_track_result_types(db_session):
    artist, album, song = await seed(db_session)
    service = SearchService(db_session)
    service._active_library_types = {"MUSIC"}
    service._get_spotify_client = AsyncMock(return_value=None)
    service._get_musicbrainz_client = AsyncMock(return_value=None)
    request = SearchRequest(
        query="Echo", search_type=SearchType.MUSIC, with_facets=True
    )
    response = SearchResponse[SearchHit].model_validate(
        await service.search(request, queue_import=False)
    )
    assert {hit.music_type: hit.id for hit in response.hits} == {
        "artist": artist.guid,
        "album": album.guid,
        "track": song.guid,
    }
    assert all(hit.in_library and hit.type == "music" for hit in response.hits)
    assert response.facets.types[0].doc_count == 3
    assert (await service.browse_local(request, allowed_libraries=["movies"]))[
        "hits"
    ] == []


@pytest.mark.asyncio
async def test_artist_and_title_search_keeps_types_facets_and_age_scope(db_session):
    artist, album, song = await seed(db_session)
    artist.title = "Morning Choir"
    album.title = "Seaside"
    song.title = "Open Window"
    song.description = album.description = artist.title
    db_session.add_all(
        [
            MediaItem(
                title=song.title, description=artist.title, media_type=MediaType.MOVIES
            ),
            MediaItem(
                title=song.title,
                description=artist.title,
                media_type=MediaType.SONGS,
                parent=album,
                min_age=18,
            ),
        ]
    )
    await db_session.flush()
    service = SearchService(db_session)
    service._active_library_types = {"MUSIC"}
    service._get_spotify_client = AsyncMock(return_value=None)
    service._get_musicbrainz_client = AsyncMock(return_value=None)
    matches = await service.search(
        SearchRequest(query="Window - Morning Choir", search_type=SearchType.MUSIC),
        queue_import=False,
    )
    assert [hit["id"] for hit in matches["hits"]] == [str(song.guid)]
    for query, item in [
        ("morning choir Open Window", song),
        ("Open Window - morning choir", song),
        ("Morning Choir – Seaside", album),
        ("Seaside Morning", album),
    ]:
        result = await service.browse_local(
            SearchRequest(query=query, with_facets=True),
            max_age=13,
        )
        assert [hit["id"] for hit in result["hits"]] == [str(item.guid)]
        assert result["facets"]["types"] == [{"key": "music", "doc_count": 1}]
    assert not (
        await service.browse_local(
            SearchRequest(query="Morning Open"), allowed_libraries=["movies"]
        )
    )["hits"]


@pytest.mark.asyncio
async def test_music_local_browse_only_expands_for_search_or_explicit_subtype(
    db_session,
):
    artist, album, song = await seed(db_session)
    service = SearchService(db_session)
    browse = await service.browse_local(SearchRequest(media_type="MUSIC"))
    assert [row["id"] for row in browse["hits"]] == [str(artist.guid)]
    for kind in (None, "MUSIC", "ALBUMS", "SONGS"):
        result = await service.browse_local(
            SearchRequest(query="Echo", media_type=kind, with_facets=True),
            max_age=13,
            allowed_libraries=["music"],
        )
        expected = {"ALBUMS": [album], "SONGS": [song]}.get(kind, [artist, album, song])
        assert {row["id"] for row in result["hits"]} == {
            str(item.guid) for item in expected
        }
        assert result["facets"]["types"] == [{"key": "music", "doc_count": 3}]


@pytest.mark.asyncio
async def test_song_album_and_artist_favorites_have_independent_status_and_covers(
    db_session, test_user
):
    from streamarr.modules.collections.services.favorite import FavoriteService

    artist, album, song = await seed(db_session)
    artist.poster_path, album.poster_path = "artist.jpg", "album.jpg"
    favorites = FavoriteService(db_session)
    for selected in (song, album):
        await favorites.change_for_item(selected, test_user.guid, True)
        assert (
            await favorites.get_status("music", selected.guid, test_user.guid)
        ).is_favorited
        assert not (
            await favorites.status_for_item(artist, test_user.guid)
        ).is_favorited
    response = await favorites.list_favorites(test_user.guid, "music")
    assert {row.media_item_guid: row.poster_url for row in response.items} == {
        song.guid: "album.jpg",
        album.guid: "album.jpg",
    }
    await favorites.change_for_item(artist, test_user.guid, True)
    await favorites.change_for_item(song, test_user.guid, False)
    assert (await favorites.status_for_item(artist, test_user.guid)).is_favorited
    assert (await favorites.status_for_item(album, test_user.guid)).is_favorited
    assert not (await favorites.status_for_item(song, test_user.guid)).is_favorited
