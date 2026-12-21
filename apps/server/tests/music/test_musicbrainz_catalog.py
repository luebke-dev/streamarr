"""Exercise the actual metadata adapter against MusicBrainz-shaped HTTP responses."""

from datetime import UTC, datetime
from unittest.mock import AsyncMock
from uuid import UUID

import httpx
import pytest
from sqlalchemy import select

from streamarr.integrations.musicbrainz import provider
from streamarr.modules.libraries.models.library import Library
from streamarr.modules.media.models.media import (
    AvailabilityStatus,
    MediaExternalId,
    MediaItem,
    MediaRelease,
    MediaType,
)
from streamarr.modules.music.services.catalog import MusicCatalog
from streamarr.modules.search.schemas.search import (
    SearchHit,
    SearchRequest,
    SearchResponse,
    SearchType,
)
from streamarr.modules.search.services.search import SearchService
from streamarr.shared.extra_data import load_extra_data

ARTIST, GROUP, EDITION, SONG, TRACK, OTHER = (str(UUID(int=n)) for n in range(1, 7))


def catalog():
    artist = {"id": ARTIST, "score": 100, "name": "Orchid"}
    credit = [{"artist": artist, "name": "Orchid"}]
    group = {
        "id": GROUP,
        "title": "Dawn",
        "primary-type": "Album",
        "first-release-date": "2023",
    }
    release = {
        "id": EDITION,
        "title": "Dawn",
        "status": "Official",
        "release-group": group,
    }
    recording = {"id": SONG, "title": "Silent Field", "length": 123000}
    return {
        "artist": {"artists": [artist]},
        "release-group": {"release-groups": [{**group, "artist-credit": credit}]},
        "recording": {
            "recordings": [
                {"id": OTHER, "title": "No matching release"},
                {
                    **recording,
                    "artist-credit": credit,
                    "releases": [
                        {**release, "id": OTHER, "status": "Bootleg"},
                        release,
                    ],
                },
            ]
        },
        f"artist/{ARTIST}": {**artist, "release-groups": [group]},
        f"release-group/{GROUP}": {
            **group,
            "artist-credit": credit,
            "releases": [release],
        },
        f"release/{EDITION}": {
            **release,
            "media": [
                {
                    "position": 1,
                    "tracks": [
                        {"position": 1, "recording": {"id": OTHER, "title": "Intro"}}
                    ],
                },
                {
                    "position": 2,
                    "tracks": [{"id": TRACK, "position": 1, "recording": recording}],
                },
            ],
        },
    }


@pytest.fixture
async def search(db_session, tmp_path, monkeypatch):
    provider._response_cache.clear()
    docs = catalog()
    calls = []

    def respond(request):
        assert request.url.params["fmt"] == "json"
        if "inc" in request.url.params:
            # Separators on the wire must not be encoded a second time.
            assert b"+" in request.url.query and b"%2B" not in request.url.query
        assert "github.com/luebke-dev/streamarr" in request.headers["user-agent"]
        endpoint = request.url.path.removeprefix("/ws/2/")
        calls.append(endpoint)
        return httpx.Response(200, json=docs[endpoint])

    now = datetime.now(UTC)
    db_session.add(
        Library(
            name="Music",
            path=str(tmp_path),
            type="MUSIC",
            enabled=True,
            plugin_id="music",
            created_at=now,
            updated_at=now,
        )
    )
    await db_session.flush()
    service = SearchService(db_session)
    monkeypatch.setattr(provider, "_reserve_request", AsyncMock(return_value=True))
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        service._musicbrainz = provider.MusicBrainz(client=http)
        yield service, calls, docs
        await service.close()


@pytest.mark.asyncio
async def test_typed_search_artist_then_song_import_and_local_reuse(db_session, search):
    service, calls, _ = search
    service._dispatch_import = AsyncMock()
    response = await service.search(
        SearchRequest(query="Orchid", search_type=SearchType.MUSIC)
    )
    result = SearchResponse[SearchHit].model_validate(response)
    hits = {hit.music_type: hit for hit in result.hits}
    assert set(hits) == {"artist", "album", "track"}
    assert hits["track"].release_mbid == UUID(EDITION)
    assert hits["track"].album_mbid == UUID(GROUP)
    assert hits["album"].poster_path.endswith(f"/release-group/{GROUP}/front-500")
    assert service._dispatch_import.await_count == 0
    assert not list(await db_session.scalars(select(MediaItem)))

    artist = MediaItem(title="Orchid", media_type=MediaType.ARTISTS)
    album = MediaItem(
        title="Dawn",
        media_type=MediaType.ALBUMS,
        parent=artist,
        poster_path="/local.jpg",
    )
    song = MediaItem(
        title="Silent Field",
        media_type=MediaType.SONGS,
        sequence_number=1,
        parent=album,
        extra_data={"disc_number": 2, "genre": "Ambient"},
        availability_status=AvailabilityStatus.AVAILABLE,
    )
    db_session.add_all([artist, album, song])
    await db_session.flush()
    imported = await service.get_or_import_item(
        media_type_str="ARTISTS", musicbrainz_id=ARTIST
    )
    assert imported == {"guid": str(artist.guid), "library_guid": None}
    assert load_extra_data(artist)["release_groups"][0]["musicbrainz_id"] == GROUP
    assert len(calls) == 4  # only the opened artist
    chosen = await service.get_or_import_item(
        media_type_str="SONGS",
        musicbrainz_id=SONG,
        album_mbid=GROUP,
        release_mbid=EDITION,
    )
    assert chosen["guid"] == str(song.guid)
    assert album.poster_path == "/local.jpg"
    assert song.availability_status == AvailabilityStatus.AVAILABLE
    assert load_extra_data(song)["musicbrainz_track"] == TRACK
    assert load_extra_data(song)["genre"] == "Ambient"
    assert len(calls) == 6
    repeat = await service.get_or_import_item(
        media_type_str="ALBUMS", musicbrainz_id=GROUP
    )
    assert repeat["guid"] == str(album.guid)
    assert len(calls) == 6
    assert len(list(await db_session.scalars(select(MediaExternalId)))) == 2
    assert len(list(await db_session.scalars(select(MediaItem)))) == 4
    assert not list(await db_session.scalars(select(MediaRelease)))
    result = await service.search(
        SearchRequest(query="Silent Field", search_type=SearchType.MUSIC)
    )
    tracks = [r for r in result["hits"] if r.get("music_type") == "track"]
    assert len(tracks) == 1 and str(tracks[0]["id"]) == str(song.guid)


@pytest.mark.asyncio
async def test_crossed_edition_or_unknown_recording_cannot_create_tracks(
    search, db_session
):
    service, _, data = search
    importer = MusicCatalog(db_session, service._musicbrainz)
    assert not await importer.album(GROUP, recording=ARTIST, edition=EDITION)
    provider._response_cache.clear()
    data[f"release/{EDITION}"]["release-group"] = {"id": OTHER}
    assert not await importer.album(GROUP, recording=SONG, edition=EDITION)
    assert not list(await db_session.scalars(select(MediaItem)))


@pytest.mark.asyncio
async def test_general_search_requires_opt_in_and_explicit_disable_wins(db_session):
    service = SearchService(db_session)
    assert await service._get_musicbrainz_client(general=True) is None
    await service._settings_service.set("plugin.musicbrainz.disabled", True)
    await service._settings_service.set(
        "plugin.musicbrainz.include_global_search", True
    )
    assert await service._get_musicbrainz_client() is None
    assert await service._get_musicbrainz_client(general=True) is None
    assert provider.MusicBrainz.cover_url("bad/id") is None


@pytest.mark.asyncio
async def test_busy_service_respects_long_retry_after_and_does_not_hold_search(
    monkeypatch,
):
    provider._response_cache.clear()
    monkeypatch.setattr(provider, "_reserve_request", AsyncMock(return_value=True))
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(429, headers={"Retry-After": "100"})
        )
    ) as http:
        client = provider.MusicBrainz(client=http)
        with pytest.raises(ConnectionError, match="MusicBrainz"):
            await client.search_artists("Orchid")
        assert provider._reserve_request.await_count == 1


@pytest.mark.asyncio
async def test_artist_and_title_fit_one_query_and_prefer_official_studio_albums(
    monkeypatch,
):
    queries = []

    def respond(request):
        queries.append(request.url.params["query"])
        if request.url.path.endswith("release-group"):
            return httpx.Response(200, json={"release-groups": []})
        studio = {"id": GROUP, "primary-type": "Album"}
        concert = {**studio, "secondary-types": ["Live"]}
        release = {"id": EDITION, "status": "Official", "release-group": studio}
        song = {
            "id": SONG,
            "title": "Open Window",
            "artist-credit": [{"artist": {"name": "Morning Choir"}}],
        }
        return httpx.Response(
            200,
            json={
                "recordings": [
                    {
                        **song,
                        "id": TRACK,
                        "title": "Open Window (Morning Choir cover)",
                        "releases": [release],
                    },
                    {
                        **song,
                        "id": OTHER,
                        "releases": [
                            {**release, "id": OTHER, "release-group": concert}
                        ],
                    },
                    {
                        **song,
                        "releases": [
                            {
                                **release,
                                "id": OTHER,
                                "date": "2011",
                                "release-group": concert,
                            },
                            {**release, "id": "invalid", "date": "2010"},
                            {**release, "date": "2012"},
                        ],
                    },
                ]
            },
        )

    monkeypatch.setattr(provider, "_reserve_request", AsyncMock(return_value=True))
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        client = provider.MusicBrainz(client=http)
        result = await client.search_tracks("Morning Choir - Open Window")
        await client.search_albums("Open Window Morning Choir")
    assert [row["mbid"] for row in result] == [SONG, OTHER, TRACK]
    assert result[0]["release_mbid"] == EDITION
    assert len(queries) == 2
    assert 'artist:"Morning Choir" AND "Open Window"' in queries[0]
    assert '"Open Window" AND artist:"Morning Choir"' in queries[1]
    assert '"Open Window Morning Choir"' in queries[1]


def test_catalog_queries_quote_operator_text_and_limit_expansion():
    assert provider._title_query('a"b', "AC/DC") == r'"a\"b" AND artist:"AC/DC"'
    assert provider._title_query(r"C:\name") == r'"C:\\name"'
    assert "artist:" not in provider._title_query("words " * 60)


@pytest.mark.asyncio
async def test_busy_spotify_only_falls_back_to_matching_musicbrainz_section(
    search, monkeypatch
):
    service, calls, _ = search
    spotify = AsyncMock()
    spotify.search_albums.return_value = []
    monkeypatch.setattr(service, "_get_spotify_client", AsyncMock(return_value=spotify))
    result = await service.search(
        SearchRequest(
            query="Orchid", media_type="ALBUMS", search_type=SearchType.MUSIC
        ),
        queue_import=False,
    )
    assert calls == ["release-group"]
    assert {row["source"] for row in result["hits"]} == {"musicbrainz"}
    spotify.search_albums.assert_awaited_once()
    spotify.search_tracks.assert_not_called()
    spotify.search_artists.assert_not_called()


@pytest.mark.asyncio
async def test_identical_track_rows_collapse_only_within_the_same_release_group(search):
    service, calls, docs = search
    rows = docs["recording"]["recordings"]
    source = next(row for row in rows if row["id"] == SONG)
    rows.extend(
        [
            {**source, "id": OTHER},
            {**source, "id": TRACK, "disambiguation": "live, 2004"},
        ]
    )
    result = await service.search(
        SearchRequest(
            query="Silent Field", media_type="SONGS", search_type=SearchType.MUSIC
        ),
        queue_import=False,
    )
    assert calls == ["recording"]
    assert [row["musicbrainz_id"] for row in result["hits"]] == [SONG, TRACK]
    assert "live, 2004" in result["hits"][1]["description"]


@pytest.mark.asyncio
async def test_typed_queries_hit_one_provider_section_and_cache_by_type(search):
    service, calls, _ = search
    for category, subtype in (
        ("SONGS", "track"),
        ("ALBUMS", "album"),
        ("ARTISTS", "artist"),
    ):
        for _ in range(2):
            response = await service.search(
                SearchRequest(
                    query="Orchid", media_type=category, search_type=SearchType.MUSIC
                )
            )
            hits = SearchResponse[SearchHit].model_validate(response).hits
            assert [hit.music_type for hit in hits] == [subtype]
    assert calls == ["recording", "release-group", "artist"]


@pytest.mark.asyncio
async def test_failed_provider_search_keeps_local_album_and_can_recover(
    db_session, search
):
    service, calls, docs = search
    album = MediaItem(
        media_type=MediaType.ALBUMS,
        title="Orchid",
        availability_status=AvailabilityStatus.AVAILABLE,
    )
    db_session.add(album)
    await db_session.flush()
    request = SearchRequest(
        query="Orchid", media_type="ALBUMS", search_type=SearchType.MUSIC
    )
    original = docs["release-group"]
    docs["release-group"] = {"error": "temporarily unavailable"}
    response = SearchResponse[SearchHit].model_validate(await service.search(request))
    assert response.partial and response.errors == ["musicbrainz_album"]
    assert [row.id for row in response.hits] == [album.guid]
    docs["release-group"] = original
    response = SearchResponse[SearchHit].model_validate(await service.search(request))
    assert calls == ["release-group", "release-group"]
    assert not response.partial and not response.errors
    assert {row.source for row in response.hits} == {"local", "musicbrainz"}


def test_catalog_cache_does_not_share_mutable_results_or_store_failures_and_oversize_payloads():
    from streamarr.modules.metadata.providers.response_cache import CatalogCache

    cache = CatalogCache(max_bytes=700)
    key = cache.key("artist", {"query": "Orchid"})
    cache.put(key, {"error": "service busy"})
    assert cache.get(key) is None
    cache.put(key, {"description": "abc" * 1000})
    assert cache.get(key) is None
    cache.put(key, {"artists": ["a"]})
    cache.get(key)["artists"].append("b")
    assert cache.get(key) == {"artists": ["a"]}
