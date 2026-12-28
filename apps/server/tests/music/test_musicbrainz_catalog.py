"""Exercise the actual metadata adapter against MusicBrainz-shaped HTTP responses."""

from contextlib import nullcontext
from datetime import UTC, date, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID

import httpx
import pytest
from sqlalchemy import select

from streamarr.integrations.musicbrainz import provider
from streamarr.modules.libraries.models.library import Library
from streamarr.modules.libraries.services import music_collection
from streamarr.modules.media.models.media import (
    AvailabilityStatus,
    MediaExternalId,
    MediaItem,
    MediaRelease,
    MediaType,
)
from streamarr.modules.metadata import tasks
from streamarr.modules.metadata.services.metadata_refresh import load_refresh_item
from streamarr.modules.music.services.catalog import MusicBrainzSource, MusicCatalog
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
    recording = {
        "id": SONG,
        "title": "Silent Field",
        "length": 123000,
        "artist-credit": credit,
        "isrcs": ["DEABC2300123"],
    }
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
        if " " in request.url.params.get("inc", ""):
            # Separators on the wire must not be encoded a second time.
            assert b"+" in request.url.query and b"%2B" not in request.url.query
        assert "github.com/luebke-dev/streamarr" in request.headers["user-agent"]
        endpoint = request.url.path.removeprefix("/ws/2/")
        if endpoint == f"release/{EDITION}":
            assert "isrcs" in request.url.params["inc"].split()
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
        service._musicbrainz = MusicBrainzSource(client=http)
        yield service, calls, docs
        await service.close()


@pytest.mark.asyncio
async def test_artist_browses_past_the_embedded_limit_and_orders_albums_first(search):
    service, _, _ = search
    brainz = await service._get_musicbrainz_client()
    rows = [
        {
            "id": str(UUID(int=n + 100)),
            "title": f"Group {n}",
            "primary-type": "Album" if n == 100 else "Single",
        }
        for n in range(102)
    ]
    first = {"release-group-count": 102, "release-groups": rows[:100]}
    second = {
        "release-group-count": 102,
        "release-groups": rows[100:],
        "release-group-offset": 100,
    }
    profile = {"id": ARTIST, "name": "Orchid", "release-groups": rows[:25]}
    brainz._request = AsyncMock(side_effect=[profile, first, second])
    details = await brainz.get_artist_details(ARTIST)
    assert len(details["release_groups"]) == 102
    assert details["release_groups"][0]["title"] == "Group 100"
    assert [call.args[1]["offset"] for call in brainz._request.await_args_list[1:]] == [
        0,
        100,
    ]
    for bad_page in (
        {},
        first,
        {**second, "release-groups": rows[:2]},
        {**second, "release-group-count": 100},
    ):
        brainz._request = AsyncMock(side_effect=[profile, first, bad_page])
        assert await brainz.get_artist_details(ARTIST, refresh=True) == {}
        assert all(call.kwargs["refresh"] for call in brainz._request.await_args_list)


@pytest.mark.asyncio
async def test_refresh_adds_verified_discography_to_the_same_artist_without_importing_albums(
    search, db_session
):
    service, calls, docs = search
    artist = MediaItem(
        title="Local name",
        media_type=MediaType.ARTISTS,
        extra_data={
            "locked_fields": ["description"],
            "release_groups": [
                {"musicbrainz_id": GROUP, "poster_path": "/local.jpg"},
            ],
        },
    )
    db_session.add(artist)
    await db_session.flush()
    db_session.add(
        MediaExternalId(
            media_item=artist, provider="musicbrainz_artist", external_id=ARTIST
        )
    )
    await db_session.commit()
    docs["release-group"]["release-group-count"] = 1
    docs[f"artist/{ARTIST}"]["country"] = "DE"
    original = await load_refresh_item(db_session, artist.guid)
    service._dispatch_import = AsyncMock()
    assert await service.refresh_artist(original)
    assert calls == [f"artist/{ARTIST}", "release-group"]
    assert list(await db_session.scalars(select(MediaItem))) == [artist]
    await db_session.refresh(artist, ["external_ids"])
    assert {e.external_id for e in artist.external_ids} == {ARTIST}
    assert artist.title == "Local name" and not artist.description
    assert artist.last_metadata_updated_at
    group = load_extra_data(artist)["release_groups"][0]
    assert group["title"] == "Dawn" and group["poster_path"] == "/local.jpg"
    assert group["release_type"] == "Album"
    service._dispatch_import.assert_not_awaited()
    # A partial response must not erase the working discography on the next refresh.
    docs["release-group"] = {}
    assert await service.refresh_artist(artist) is False
    assert load_extra_data(artist)["release_groups"] == [group]


@pytest.mark.asyncio
async def test_worker_updates_the_existing_artist_and_announces_only_a_result(
    db_session, search, monkeypatch
):
    service, calls, docs = search
    artist = MediaItem(title="Orchid", media_type=MediaType.ARTISTS)
    db_session.add(
        MediaExternalId(
            media_item=artist, provider="musicbrainz_artist", external_id=ARTIST
        )
    )
    await db_session.commit()
    docs["release-group"]["release-group-count"] = 1
    messages = AsyncMock()
    monkeypatch.setattr(music_collection, "get_redis_event_service", lambda: messages)
    monkeypatch.setattr(
        tasks,
        "sessionmanager",
        SimpleNamespace(session=lambda: nullcontext(db_session)),
    )
    monkeypatch.setattr(
        SearchService,
        "_get_musicbrainz_client",
        AsyncMock(return_value=service._musicbrainz),
    )
    await tasks.refresh_media_item_metadata(str(artist.guid))
    messages.publish_media_item_updated.assert_awaited_once_with(
        artist.guid, "children_updated", {"discography_updated": True}
    )
    assert calls == [f"artist/{ARTIST}", "release-group"]
    assert load_extra_data(artist)["release_groups"][0]["title"] == "Dawn"
    docs["release-group"] = {}
    await tasks.refresh_media_item_metadata(str(artist.guid))
    messages.publish_media_item_updated.assert_awaited_with(
        artist.guid, "children_updated", {"discography_updated": False}
    )
    monkeypatch.setattr(
        SearchService, "_acquire_import_lock", AsyncMock(return_value=False)
    )
    await tasks.refresh_media_item_metadata(str(artist.guid))
    assert messages.publish_media_item_updated.await_count == 2


@pytest.mark.asyncio
async def test_artist_refresh_rejects_other_owners(search, db_session):
    service, _, docs = search
    brainz = await service._get_musicbrainz_client()
    docs["release-group"]["release-group-count"] = 1
    first = MediaItem(title="One", media_type=MediaType.ARTISTS)
    second = MediaItem(title="Two", media_type=MediaType.ARTISTS)
    db_session.add_all([first, second])
    await db_session.flush()
    db_session.add(
        MediaExternalId(
            media_item=first, provider="musicbrainz_artist", external_id=ARTIST
        )
    )
    await db_session.commit()
    assert not await MusicCatalog(db_session, brainz).artist(ARTIST, existing=second)
    assert not load_extra_data(second).get("release_groups")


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
    assert load_extra_data(song)["musicbrainz_artist_ids"] == [ARTIST]
    assert load_extra_data(album)["musicbrainz_artist_ids"] == [ARTIST]
    assert load_extra_data(song)["isrcs"] == ["DEABC2300123"]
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
    redis = AsyncMock()
    monkeypatch.setattr(provider, "_next_request_time", 0.0)
    monkeypatch.setattr(provider, "get_redis", AsyncMock(return_value=redis))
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
        redis.set.assert_awaited_once_with(provider._RATE_KEY, "1", nx=True, ex=100)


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
async def test_only_requested_musicbrainz_section_is_queried(search):
    service, calls, _ = search
    result = await service.search(
        SearchRequest(
            query="Orchid", media_type="ALBUMS", search_type=SearchType.MUSIC
        ),
        queue_import=False,
    )
    assert calls == ["release-group"]
    assert {row["source"] for row in result["hits"]} == {"musicbrainz"}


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


@pytest.mark.asyncio
async def test_every_format_and_qualifier_survives_metadata_refresh_and_import(
    search, db_session
):
    service, calls, docs = search
    primary = {"primary-type": "Album", "secondary-types": ["Live", "Compilation"]}
    docs[f"release-group/{GROUP}"].update(primary)
    docs[f"artist/{ARTIST}"]["release-groups"][0].update(primary)
    docs[f"artist/{ARTIST}"]["release-groups"].extend(
        [
            {
                "id": OTHER,
                "title": "Radio",
                "primary-type": "Broadcast",
                "secondary-types": [],
            },
            {
                "id": TRACK,
                "title": "Unclassified",
                "primary-type": None,
                "secondary-types": None,
            },
        ]
    )
    catalog = MusicCatalog(db_session, await service._get_musicbrainz_client())
    artist = await catalog.artist(ARTIST)
    releases = load_extra_data(artist)["release_groups"]
    assert [(r["release_type"], r["secondary_types"]) for r in releases] == [
        ("Album", ["Live", "Compilation"]),
        ("Broadcast", []),
        (None, []),
    ]
    album = await catalog.album(GROUP)
    assert load_extra_data(album)["secondary_types"] == ["Live", "Compilation"]
    assert load_extra_data(album)["release_type"] == "Album"
    assert calls == [f"artist/{ARTIST}", f"release-group/{GROUP}", f"release/{EDITION}"]


@pytest.mark.asyncio
async def test_artist_country_placeholder_becomes_profile_then_verified_article(
    search, db_session
):
    service, _, docs = search
    profile = docs[f"artist/{ARTIST}"]
    profile.update(
        {
            "country": "US",
            "begin-area": {"name": "First City"},
            "life-span": {"begin": "1992-02-01"},
            "genres": [{"name": "pop", "count": 1}, {"name": "hip hop", "count": 10}],
            "relations": [
                {
                    "type": "wikidata",
                    "url": {"resource": "https://www.wikidata.org/wiki/Q72"},
                }
            ],
        }
    )
    docs["release-group"]["release-group-count"] = 1
    brainz = await service._get_musicbrainz_client()
    catalog = MusicCatalog(db_session, brainz)
    artist = MediaItem(
        title="Orchid",
        description="US",
        media_type=MediaType.ARTISTS,
        extra_data={"kept": True},
    )
    db_session.add(artist)
    await db_session.flush()
    assert await catalog.artist(ARTIST) is artist
    assert artist.description == "hip hop · First City · 1992"
    assert load_extra_data(artist)["kept"]
    brainz.get_artist_biography = AsyncMock(
        return_value={
            "text": "Example description.",
            "language": "de",
            "page_id": 99,
        }
    )
    assert await service.refresh_artist(
        await load_refresh_item(db_session, artist.guid)
    )
    assert artist.description == "Example description."
    assert load_extra_data(artist)["artist_biography"] == {
        "language": "de",
        "page_id": 99,
    }
    brainz.get_artist_biography.assert_awaited_once_with("Q72", refresh=True)
    brainz.get_artist_biography.return_value = None
    assert await service.refresh_artist(artist)
    assert artist.description == "Example description."
    assert load_extra_data(artist)["metadata_provenance"]["description"] == "wikipedia"
    await catalog.media.update(artist.guid, description="Hand written.", commit=False)
    assert "artist_biography" not in load_extra_data(artist)
    brainz.get_artist_biography.reset_mock()
    assert await service.refresh_artist(
        await load_refresh_item(db_session, artist.guid)
    )
    assert artist.description == "Hand written."
    brainz.get_artist_biography.assert_not_awaited()


@pytest.mark.asyncio
async def test_catalog_hyphen_variants_link_only_one_unambiguous_name(db_session):
    existing = MediaItem(title="North-South", media_type=MediaType.ARTISTS)
    db_session.add(existing)
    await db_session.flush()
    collection = music_collection.MusicCollection(db_session)
    assert (
        await collection.reference(
            MediaType.ARTISTS, "musicbrainz_artist", ARTIST, "North‐South"
        )
        is existing
    )
    second = MediaItem(title="North‑South", media_type=MediaType.ARTISTS)
    db_session.add(second)
    await db_session.flush()
    candidate = await collection.reference(
        MediaType.ARTISTS, "musicbrainz_artist", OTHER, "North‐South"
    )
    assert candidate.guid not in {existing.guid, second.guid}
    assert existing.title == "North-South"


@pytest.mark.asyncio
async def test_open_large_artist_before_discography_without_saving_partial_pages(
    search, db_session, monkeypatch
):
    service, calls, docs = search
    group = docs["release-group"]["release-groups"][0]
    docs[f"artist/{ARTIST}"]["release-groups"] = [
        dict(group, id=str(UUID(int=i))) for i in range(1, 26)
    ]

    async def queue(guid):
        # A fast worker must be able to acquire the artist lock immediately.
        assert await service._acquire_import_lock("ARTISTS", ARTIST)
        await service._release_import_lock("ARTISTS", ARTIST)
        assert await db_session.get(MediaItem, UUID(guid))

    task = AsyncMock(side_effect=queue)
    monkeypatch.setattr(tasks.refresh_media_item_metadata, "kiq", task)
    imported = await service.get_or_import_item(
        media_type_str="ARTISTS", musicbrainz_id=ARTIST
    )
    assert imported
    assert calls == [f"artist/{ARTIST}"]
    task.assert_awaited_once_with(imported["guid"])
    item = await load_refresh_item(db_session, UUID(imported["guid"]))
    assert item.title == "Orchid"
    assert "release_groups" not in load_extra_data(item)
    # A missing page never replaces the artist with an empty or partial catalog.
    docs["release-group"] = {}
    assert await service.refresh_artist(item) is False
    assert "release_groups" not in load_extra_data(item)
    docs["release-group"] = {"release-group-count": 1, "release-groups": [group]}
    assert await service.refresh_artist(item) is True
    assert load_extra_data(item)["release_groups"][0]["title"] == "Dawn"
    assert list(await db_session.scalars(select(MediaItem))) == [item]


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["MUSIC", "ARTISTS", "ALBUMS", "SONGS"])
async def test_selection_respects_disabled_catalog(
    search, db_session, monkeypatch, kind
):
    service, calls, _ = search
    monkeypatch.setattr(
        service, "_get_musicbrainz_client", AsyncMock(return_value=None)
    )
    result = await service.get_or_import_item(
        media_type_str=kind,
        musicbrainz_id=ARTIST,
        album_mbid=GROUP,
        release_mbid=EDITION,
    )
    assert result is None
    assert not calls and not list(await db_session.scalars(select(MediaItem)))


@pytest.mark.asyncio
async def test_partial_or_mismatched_artist_cannot_create_catalog_entries(
    search, db_session
):
    service, _, docs = search
    for wrong in ({}, {"id": OTHER, "name": "Orchid"}):
        docs[f"artist/{ARTIST}"] = wrong
        provider._response_cache.clear()
        assert (
            await service.get_or_import_item(
                media_type_str="ARTISTS", musicbrainz_id=ARTIST
            )
            is None
        )
        assert not list(await db_session.scalars(select(MediaItem)))


@pytest.mark.asyncio
async def test_album_notifies_the_artist_and_album_once_after_commit(
    search, db_session, monkeypatch
):
    service, _, _ = search
    events = AsyncMock()
    monkeypatch.setattr(music_collection, "get_redis_event_service", lambda: events)
    original = db_session.commit
    committed = AsyncMock(wraps=original)
    monkeypatch.setattr(db_session, "commit", committed)

    async def verify(*_args):
        committed.assert_awaited_once()

    events.publish_media_item_updated.side_effect = verify
    response = await service.get_or_import_item(
        media_type_str="ALBUMS", musicbrainz_id=GROUP
    )
    album = await db_session.get(MediaItem, UUID(response["guid"]))
    assert [
        call.args for call in events.publish_media_item_updated.await_args_list
    ] == [
        (album.parent_guid, "children_updated", {}),
        (album.guid, "children_updated", {}),
    ]


@pytest.mark.asyncio
async def test_busy_catalog_slows_all_sections_and_allows_recovery(monkeypatch):
    redis = AsyncMock()
    redis.set.side_effect = [True, False, True]
    clock = SimpleNamespace(monotonic=lambda: now[0])
    now = [25.0]
    waits = []

    async def advance(seconds):
        waits.append(seconds)
        now[0] += seconds

    monkeypatch.setattr(provider, "_next_request_time", 0.0)
    monkeypatch.setattr(provider, "get_redis", AsyncMock(return_value=redis))
    monkeypatch.setattr(provider, "time", clock)
    monkeypatch.setattr(provider, "asyncio", SimpleNamespace(sleep=advance))
    replies = iter(
        [
            httpx.Response(503, headers={"Retry-After": "1"}),
            httpx.Response(200, json={"artists": []}),
        ]
    )
    provider._response_cache.clear()
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: next(replies))
    ) as http:
        client = provider.MusicBrainz(client=http)
        assert await client.search_artists("Sunlight") == []
        assert await client.search_artists("Sunlight") == []
    assert waits == [2]
    redis.expire.assert_awaited_once_with(provider._RATE_KEY, 2, gt=True)


@pytest.mark.asyncio
async def test_other_worker_cooldown_does_not_hold_interactive_search(monkeypatch):
    redis = AsyncMock()
    redis.set.return_value = False
    redis.pttl.return_value = 120000
    monkeypatch.setattr(provider, "get_redis", AsyncMock(return_value=redis))
    monkeypatch.setattr(provider, "_next_request_time", 0.0)
    assert not await provider._reserve_request()
    redis.pttl.assert_awaited_once_with(provider._RATE_KEY)


@pytest.mark.asyncio
async def test_queued_music_lookup_reuses_response_completed_while_waiting(monkeypatch):
    provider._response_cache.clear()

    async def fill_cache():
        key = provider._response_cache.key("artist", {"query": '"Elk"', "limit": 20})
        provider._response_cache.put(key, {"artists": [{"name": "Elk"}]})
        return True

    monkeypatch.setattr(provider, "_reserve_request", fill_cache)
    http = AsyncMock()
    client = provider.MusicBrainz(client=http)
    assert (await client.search_artists("Elk"))[0]["name"] == "Elk"
    http.get.assert_not_awaited()


@pytest.mark.asyncio
async def test_new_recordings_require_an_exact_first_release_and_primary_credit(
    search, db_session
):
    service, calls, docs = search
    brainz = await service._get_musicbrainz_client()
    row = docs["recording"]["recordings"][1]
    row["first-release-date"] = "2026-01-02"
    row["releases"][-1]["date"] = "2026-01-02"
    original = row["releases"][-1]
    docs["recording"]["recordings"].extend(
        [
            {**row, "first-release-date": "2022-05-01"},
            {**row, "first-release-date": "2026"},
            {**row, "first-release-date": "2026-01-03"},
            {**row, "video": True},
            {
                **row,
                "artist-credit": [{"artist": {"id": OTHER}}, *row["artist-credit"]],
            },
            {**row, "releases": [{**original, "status": "Bootleg"}]},
            {**row, "releases": [{**original, "date": "2026-01-09"}]},
            {
                **row,
                "releases": [
                    {
                        **original,
                        "release-group": {
                            **original["release-group"],
                            "secondary-types": ["Compilation"],
                        },
                    }
                ],
            },
        ]
    )
    hits = await brainz.new_recordings(ARTIST, date(2025, 12, 27), date(2026, 1, 2))
    assert len(hits) == 1
    [hit] = hits
    assert (hit.recording_id, hit.album_id, hit.edition_id) == (SONG, GROUP, EDITION)
    assert hit.first_release_date == date(2026, 1, 2)
    assert calls == ["recording"]
    assert await brainz.catalog_recording(db_session, OTHER, hit) is None
    assert await db_session.scalar(select(MediaItem)) is None
    guid = await brainz.catalog_recording(db_session, ARTIST, hit)
    song = await db_session.get(MediaItem, guid)
    assert song.extra_data["musicbrainz_recording"] == SONG
    assert not list(await db_session.scalars(select(MediaRelease)))


@pytest.mark.asyncio
async def test_recording_source_registry_closes_clients_and_respects_disabled_provider(
    db_session,
):
    from streamarr.modules.metadata.services.metadata import MetadataService

    service = MetadataService(db_session)
    async with service.recording_providers() as sources:
        assert set(sources) == {"musicbrainz"}
        assert isinstance(sources["musicbrainz"], MusicBrainzSource)
        client = sources["musicbrainz"].client
        assert not client.is_closed
    assert client.is_closed
    await service.set_provider_config("musicbrainz", {"disabled": True})
    async with service.recording_providers() as sources:
        assert not sources


@pytest.mark.asyncio
@pytest.mark.parametrize("unavailable", ["release-group", "release"])
async def test_radar_defers_an_incomplete_album_lookup(
    db_session, monkeypatch, unavailable
):
    """A missing recording can be skipped. An interrupted lookup cannot."""
    from streamarr.modules.metadata.providers.recordings import NewRecording

    docs = catalog()
    status = 503
    monkeypatch.setattr(provider, "_reserve_request", AsyncMock(return_value=True))
    monkeypatch.setattr(provider, "_defer_requests", AsyncMock(return_value=False))
    monkeypatch.setattr(provider, "_response_cache", provider.CatalogCache())

    def respond(request):
        endpoint = request.url.path.removeprefix("/ws/2/")
        if endpoint.split("/")[0] == unavailable:
            return httpx.Response(status, headers={"Retry-After": "30"})
        return httpx.Response(200, json=docs[endpoint])

    entry = NewRecording(SONG, "Test", date(2026, 1, 2), GROUP, EDITION)
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        source = MusicBrainzSource(client=http)
        with pytest.raises(ConnectionError):
            await source.catalog_recording(db_session, ARTIST, entry)
        # Ordinary album lookups still degrade gracefully during a busy period.
        assert (
            await MusicCatalog(db_session, source).album(GROUP, edition=EDITION) is None
        )
        status = 404
        assert await source.catalog_recording(db_session, ARTIST, entry) is None
    assert not list(await db_session.scalars(select(MediaItem)))
