"""Home and library rows require a local source or a usable offer, including before limits."""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy import select

from streamarr.modules.acquisition import tasks
from streamarr.modules.collections.models.list import ListItemType
from streamarr.modules.collections.models.page_layout import (
    PageLayout,
    PageSection,
    SectionType,
)
from streamarr.modules.collections.services.list import ListService
from streamarr.modules.downloads.models.downloader import Downloader
from streamarr.modules.gaming.models.platform import Platform
from streamarr.modules.libraries.services.catalog_availability import browse_sources
from streamarr.modules.media.models.genre import Genre
from streamarr.modules.media.models.media import (
    AvailabilityStatus,
    MediaFile,
    MediaItem,
    MediaRelease,
    MediaReleaseLink,
    MediaType,
)
from streamarr.modules.recommendations.services.trending import TrendingService

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("client_config")]


def card(title, kind=MediaType.MOVIES, *, local=False, parent=None, **kw):
    item = MediaItem(guid=uuid4(), title=title, media_type=kind, parent=parent, **kw)
    if local:
        item.files.append(MediaFile(file_path=f"/test/{item.guid}"))
    return item


def offer(
    item,
    title="Example",
    *,
    transport="nzb",
    url="https://example.invalid/release",
    blocked=False,
    rejected=False,
):
    row = MediaRelease(title=title, blacklisted_reason="failed" if rejected else None)
    if transport:
        row.links.append(
            MediaReleaseLink(
                link_type=transport,
                link=url,
                blacklisted_reason="failed" if blocked else None,
            )
        )
    item.releases.append(row)
    return row


@pytest.fixture
async def client_config(db_session, monkeypatch):
    client = Downloader(
        guid=uuid4(),
        type="usenet_downloader",
        label="Usenet",
        host="http://usenet-downloader:3000",
    )
    db_session.add(client)
    await db_session.flush()
    for task in (tasks.search_media_item_releases, tasks.auto_download_media_item):
        monkeypatch.setattr(task, "kiq", AsyncMock())
    yield client
    tasks.search_media_item_releases.kiq.assert_not_awaited()
    tasks.auto_download_media_item.kiq.assert_not_awaited()


async def selected(db, media_type=None, *, age=None, mode=None):
    sources = await browse_sources(db, age, media_type)
    query = select(MediaItem.title).where(sources.condition(mode))
    if media_type:
        query = query.where(MediaItem.media_type == media_type)
    return set(await db.scalars(query))


async def test_ready_requires_a_release_with_a_usable_link(db_session, client_config):
    stale = card("imported", availability_status=AvailabilityStatus.DOWNLOADABLE)
    ghost = card("gone", availability_status=AvailabilityStatus.AVAILABLE)
    for spec in (
        {"transport": None},
        {"transport": "spotify"},
        {"url": "   "},
        {"rejected": True},
        {"blocked": True},
        {"transport": "magnet"},
    ):
        offer(stale, **spec)
    ready = card("ready")
    offer(ready, blocked=True)
    offer(ready)
    local = card("file", local=True)
    offer(local)
    db_session.add_all([stale, ghost, ready, local])
    await db_session.flush()
    assert await selected(db_session) == {"ready", "file"}
    assert await selected(db_session, mode="none") == {"gone", "imported"}
    assert await selected(db_session, mode="releases") == {"ready"}
    assert await selected(db_session, mode="local") == {"file"}
    await db_session.delete(client_config)
    await db_session.flush()
    assert await selected(db_session) == {"file"}


async def test_collections_use_real_accessible_descendants(db_session, monkeypatch):
    show = card("Series", MediaType.SHOWS, min_age=6)
    season = card("Season", MediaType.SEASONS, parent=show)
    episode = card("Episode", MediaType.EPISODES, parent=season)
    offer(episode)
    restricted = card("Restricted", MediaType.SHOWS, min_age=6)
    adult = card(
        "Rated episode", MediaType.EPISODES, parent=restricted, local=True, min_age=16
    )
    artist = card("Artist", MediaType.ARTISTS)
    album = card("Album", MediaType.ALBUMS, parent=artist)
    song = card("Song", MediaType.SONGS, parent=album, local=True)
    author = card("Author", MediaType.AUTHORS)
    book = card("Book", MediaType.BOOKS, parent=author)
    offer(book)
    db_session.add_all([episode, adult, song, book, card("No songs", MediaType.ALBUMS)])
    await db_session.flush()
    assert await selected(db_session, MediaType.SHOWS, age=12) == {"Series"}
    assert await selected(db_session, MediaType.SHOWS) == {"Series", "Restricted"}
    assert await selected(db_session, MediaType.ARTISTS) == {"Artist"}
    assert await selected(db_session, MediaType.ALBUMS) == {"Album"}
    assert await selected(db_session, MediaType.AUTHORS) == {"Author"}
    monkeypatch.setattr(
        "streamarr.modules.libraries.services.catalog_availability.instant_categories",
        AsyncMock(return_value=set()),
    )
    assert await selected(db_session, MediaType.SHOWS) == {"Restricted"}
    assert await selected(db_session, MediaType.ARTISTS) == {"Artist"}
    assert await selected(db_session, MediaType.AUTHORS) == set()


async def test_game_platform_and_coordinator_are_checked_in_batches(db_session):
    steam = card(
        "Configured", MediaType.GAMES, extra_data={"coordinator": {"profile": "steam"}}
    )
    no_rom = card(
        "Empty", MediaType.GAMES, extra_data={"coordinator": {"profile": "retro"}}
    )
    pc, ambiguous, single = (
        card(name, MediaType.GAMES) for name in ("PC", "Ambiguous", "Single")
    )
    offer(pc, "Example.PC.Game")
    n64 = Platform(name="Nintendo 64")
    ambiguous.platforms = [n64, Platform(name="Super Nintendo")]
    single.platforms = [n64]
    offer(ambiguous)
    offer(single)
    db_session.add_all(
        [steam, no_rom, pc, ambiguous, single, card("ROM", MediaType.GAMES, local=True)]
    )
    await db_session.flush()
    assert await selected(db_session, MediaType.GAMES) == {
        "Configured",
        "PC",
        "Single",
        "ROM",
    }


async def test_filtered_before_each_row_limit_without_changing_user_lists(
    client,
    db_session,
    user_headers,
):
    genre = Genre(id=42, name="Science")
    local = card(
        "Library match",
        local=True,
        poster_path="poster.jpg",
        extra_data={"logo_path": "/movie-logo.png", "other": "not for cards"},
        genres=[genre],
        created_at=datetime.now(UTC) - timedelta(days=1),
    )
    stale = card(
        "Library missing",
        genres=[genre],
        availability_status=AvailabilityStatus.DOWNLOADABLE,
    )
    db_session.add_all([stale, local])
    await db_session.flush()
    service = ListService(db_session)
    trend = await TrendingService(db_session)._get_or_create_system_list(
        update_source="trending_movies", name="Trending", description="Trending"
    )
    entries = [
        (stale.guid, ListItemType.MOVIE.value, 0),
        (local.guid, ListItemType.MOVIE.value, 1),
    ]
    await service.replace_items(trend.guid, entries)
    for item in (local, stale):
        response = await client.post(
            f"/api/favorites/movies/{item.guid}", headers=user_headers
        )
        assert response.status_code == 200
    sections = [
        (SectionType.HERO_CAROUSEL, {}),
        (SectionType.LATEST_ITEMS, {}),
        (SectionType.LIST, {"list_guid": str(trend.guid)}),
        (SectionType.GENRE, {"genre_id": 42}),
        (SectionType.DYNAMIC_SEARCH, {"filters": {"sort_by": "created_at"}}),
        (SectionType.FAVORITES, {}),
    ]
    db_session.add(
        PageLayout(
            name="Home",
            slug="home",
            sections=[
                PageSection(
                    section_type=kind,
                    order_index=index,
                    config={"max_items": 1, **config},
                )
                for index, (kind, config) in enumerate(sections)
            ],
        )
    )
    await db_session.commit()
    for route in ("slug/home", "media-type/movies"):
        response = await client.get(
            f"/api/page-layouts/{route}/rendered", headers=user_headers
        )
        assert response.status_code == 200
        rendered = response.json()["sections"]
        rows = {
            s["section_type"]: [i["title"] for i in s["rendered_items"]]
            for s in rendered
        }
        # Only the first visible section gets the single usable title.
        assert rows == {SectionType.HERO_CAROUSEL.value: [local.title]}
        assert rendered[0]["rendered_items"][0]["extra_data"] == {
            "logo_path": "/movie-logo.png"
        }
        assert all(
            row["rendered_items"][0]["availability_status"] == "available"
            for row in rendered
        )
        assert local.availability_status == AvailabilityStatus.UNKNOWN
    url = "/api/genres/with-items?max_items_per_genre=1"
    for suffix, expected in (("", stale), ("&available_only=true", local)):
        response = await client.get(url + suffix, headers=user_headers)
        assert response.json()[0]["items"][0]["guid"] == str(expected.guid)
    for url in (
        f"/api/lists/{trend.guid}/items",
        "/api/favorites",
        "/api/suggestions/latest",
    ):
        for suffix, count in (("?available_only=true", 1), ("", 2)):
            response = await client.get(url + suffix, headers=user_headers)
            assert response.status_code == 200
            assert len(response.json()["items"]) == count
    for extra, count in (
        ({}, 2),
        ({"availability": "ready"}, 1),
        ({"availability": "none"}, 1),
    ):
        response = await client.post(
            "/api/search/local",
            headers=user_headers,
            json={"query": "Library", "with_facets": True, **extra},
        )
        assert response.status_code == 200
        assert response.json()["total"] == count
        if extra.get("availability") == "none":
            hit = response.json()["hits"][0]
            assert hit["title"] == stale.title
            assert hit["availability_status"] == "unknown"
        assert response.json()["facets"]["types"][0]["doc_count"] == count


async def test_dynamic_hero_only_exposes_valid_series_logos(
    client, db_session, user_headers
):
    shows = []
    for title, logo in (
        ("Logo", "/show-42.webp"),
        ("Missing", None),
        ("Invalid", "https://example.invalid/logo.png"),
        ("Bad data", {"path": "/invalid.png"}),
    ):
        show = card(
            title,
            MediaType.SHOWS,
            backdrop_path="/wide.jpg",
            extra_data={"logo_path": logo, "other": "not for cards"},
        )
        shows.append(card("Episode", MediaType.EPISODES, parent=show, local=True))
    layout = PageLayout(
        name="Home",
        slug="home",
        sections=[
            PageSection(
                section_type=SectionType.HERO_CAROUSEL,
                order_index=0,
                config={
                    "source_type": "dynamic_search",
                    "filters": {"media_type": "SHOWS"},
                },
            )
        ],
    )
    db_session.add_all([layout, *shows])
    await db_session.commit()
    for route in ("slug/home", "media-type/shows"):
        response = await client.get(
            f"/api/page-layouts/{route}/rendered", headers=user_headers
        )
        assert response.status_code == 200
        slides = response.json()["sections"][0]["rendered_items"]
        assert {item["title"]: item.get("extra_data") for item in slides} == {
            "Logo": {"logo_path": "/show-42.webp"},
            "Missing": None,
            "Invalid": None,
            "Bad data": None,
        }


async def test_visible_order_wins_after_continue_and_every_row_is_refilled(
    client, db_session, test_user, user_headers
):
    from streamarr.modules.playback.models.viewing_history import ViewingHistory

    now = datetime.now(UTC)
    genre = Genre(name="Shared")
    movies = [
        card(
            f"Pick {i}",
            local=True,
            genres=[genre],
            created_at=now - timedelta(days=i),
            poster_path="poster.jpg",
        )
        for i in range(10)
    ]
    db_session.add_all(movies)
    await db_session.flush()
    db_session.add(
        ViewingHistory(
            user_guid=test_user.guid,
            media_item_guid=movies[0].guid,
            progress_seconds=60,
            progress_percentage=25,
        )
    )
    latest = PageSection(
        section_type=SectionType.LATEST_ITEMS, order_index=0, config={"max_items": 2}
    )
    dynamic = PageSection(
        section_type=SectionType.DYNAMIC_SEARCH,
        order_index=1,
        config={"max_items": 2, "filters": {"sort_by": "created_at"}},
    )
    genres = PageSection(
        section_type=SectionType.ALL_GENRES,
        order_index=2,
        config={"max_items_per_genre": 3},
    )
    resume = PageSection(section_type=SectionType.CONTINUE_WATCHING, order_index=3)
    db_session.add(
        PageLayout(name="Home", slug="home", sections=[latest, dynamic, genres, resume])
    )
    await db_session.commit()

    async def get_page(scope="slug/home", include_empty=False):
        result = await client.get(
            f"/api/page-layouts/{scope}/rendered",
            headers=user_headers,
            params={"include_empty": include_empty},
        )
        assert result.status_code == 200
        return {s["section_type"]: s for s in result.json()["sections"]}

    def titles(row):
        return [i["title"] for i in row.get("rendered_items", row.get("items"))]

    async def arrange(*, hidden=()):
        result = await client.put(
            "/api/users/me/display-preferences/home",
            headers=user_headers,
            json={
                "preference_id": "home",
                "custom": {
                    "order": [str(dynamic.guid), str(latest.guid)],
                    "hidden": [str(row.guid) for row in hidden],
                },
            },
        )
        assert result.status_code == 200

    rows = await get_page()
    assert "continue_watching" in rows
    assert titles(rows["latest_items"]) == ["Pick 1", "Pick 2"]
    assert titles(rows["dynamic_search"]) == ["Pick 3", "Pick 4"]
    assert titles(rows["all_genres"]["rendered_genres"][0]) == [
        "Pick 5",
        "Pick 6",
        "Pick 7",
    ]
    # A game or video started on another device after the first page loaded.
    route = "/api/page-layouts/slug/home/rendered"
    response = await client.get(
        route,
        headers=user_headers,
        params={"continuing": [str(movies[1].guid), str(movies[2].guid)]},
    )
    assert (
        response.status_code == 200 and "no-store" in response.headers["cache-control"]
    )
    live = {s["section_type"]: s for s in response.json()["sections"]}
    assert titles(live["latest_items"]) == ["Pick 3", "Pick 4"]
    assert titles(live["dynamic_search"]) == ["Pick 5", "Pick 6"]
    assert titles((await get_page())["latest_items"]) == ["Pick 1", "Pick 2"]
    for invalid in (["bad-id"], [str(uuid4()) for _ in range(41)]):
        assert (
            await client.get(
                route, headers=user_headers, params={"continuing": invalid}
            )
        ).status_code == 422

    await arrange()
    rows = await get_page()
    assert titles(rows["dynamic_search"]) == ["Pick 1", "Pick 2"]
    assert titles(rows["latest_items"]) == ["Pick 3", "Pick 4"]
    await arrange(hidden=[dynamic, resume])
    rows = await get_page()
    assert "dynamic_search" not in rows and "continue_watching" not in rows
    assert titles(rows["latest_items"]) == ["Pick 0", "Pick 1"]
    editor = await get_page(include_empty=True)
    assert editor["dynamic_search"]["rendered_items"] == []
    assert titles(editor["latest_items"]) == ["Pick 0", "Pick 1"]
    # A library can inherit Home's layout, never its personal display preferences.
    library = await get_page("media-type/movies")
    assert titles(library["latest_items"]) == ["Pick 1", "Pick 2"]
    assert titles(library["dynamic_search"]) == ["Pick 3", "Pick 4"]


async def test_genres_assign_in_visible_order_and_skip_short_rows_without_losing_candidates(
    client, db_session, user_headers
):
    now = datetime.now(UTC)
    first, short, last = (Genre(name=name) for name in ("Action", "Crime", "Drama"))
    movies = [
        card(
            f"Movie {i}",
            local=True,
            created_at=now - timedelta(days=i),
            genres=([first] if i < 9 else []) + ([short] if i == 6 else []) + [last],
        )
        for i in range(12)
    ]
    # A duplicate in the first six must not prevent the second genre from filling.
    db_session.add_all(movies)
    db_session.add(
        card("No source", created_at=now + timedelta(days=1), genres=[first])
    )
    db_session.add(
        PageLayout(
            name="Home",
            slug="home",
            sections=[
                PageSection(
                    section_type=SectionType.ALL_GENRES,
                    order_index=0,
                    config={
                        "max_items_per_genre": 6,
                        "filters": {"availability": "local"},
                    },
                ),
            ],
        )
    )
    await db_session.commit()
    for scope in ("slug/home", "media-type/movies"):
        response = await client.get(
            f"/api/page-layouts/{scope}/rendered", headers=user_headers
        )
        assert response.status_code == 200
        genres = response.json()["sections"][0]["rendered_genres"]
        assert [row["name"] for row in genres] == (
            ["Action", "Drama"]
            if scope == "slug/home"
            else ["Action", "Crime", "Drama"]
        )
        assert len(genres[0]["items"]) == 6
        ordered = [i["title"] for row in genres for i in row["items"]]
        assert ordered == [m.title for m in movies]
    # The full genre and full library remain available from the search page.
    result = await client.post(
        "/api/search/local",
        headers=user_headers,
        json={
            "genre_id": last.id,
            "availability": "ready",
            "sort_by": "created_at",
        },
    )
    assert result.json()["total"] == 12


async def test_continue_reserves_the_next_episodes_show_and_the_tracks_album(
    client, db_session, test_user, user_headers
):
    from streamarr.modules.playback.models.viewing_history import ViewingHistory

    show = card("Shared title", MediaType.SHOWS)
    season = card("S01", MediaType.SEASONS, parent=show, sequence_number=1)
    first = card(
        "Episode 1", MediaType.EPISODES, parent=season, sequence_number=1, local=True
    )
    second = card(
        "Episode 2", MediaType.EPISODES, parent=season, sequence_number=2, local=True
    )
    artist = card("Artist", MediaType.ARTISTS)
    album = card("Album", MediaType.ALBUMS, parent=artist)
    track = card("Track", MediaType.SONGS, parent=album, local=True)
    movie = card("Shared title", MediaType.MOVIES, local=True)
    db_session.add_all([show, season, first, second, artist, album, track, movie])
    db_session.add_all(
        [
            ViewingHistory(
                user_guid=test_user.guid,
                media_item_guid=first.guid,
                is_completed=True,
                progress_seconds=60,
                progress_percentage=100,
            ),
            ViewingHistory(
                user_guid=test_user.guid,
                media_item_guid=track.guid,
                progress_seconds=60,
                progress_percentage=25,
            ),
        ]
    )
    db_session.add(
        PageLayout(
            name="Home",
            slug="home",
            sections=[
                PageSection(section_type=SectionType.FAVORITES, order_index=0),
                PageSection(section_type=SectionType.CONTINUE_WATCHING, order_index=1),
            ],
        )
    )
    await db_session.commit()
    service = ListService(db_session)
    for item, kind in [
        (show, "SHOW"),
        (second, "EPISODE"),
        (movie, "MOVIE"),
        (album, "MUSIC"),
        (track, "MUSIC"),
    ]:
        await service.change_favorite(test_user.guid, item.guid, kind, True)
    response = await client.get(
        "/api/page-layouts/slug/home/rendered", headers=user_headers
    )
    assert response.status_code == 200
    rows = {r["section_type"]: r for r in response.json()["sections"]}
    assert [i["guid"] for i in rows["favorites"]["rendered_items"]] == [str(movie.guid)]
    assert rows["continue_watching"]["rendered_items"] == []


async def test_similar_filters_tmdb_and_genres_before_limit(
    client, db_session, user_headers, test_user, monkeypatch
):
    from streamarr.modules.media.models.media import MediaExternalId
    from streamarr.modules.recommendations.services.recommendation import (
        RecommendationService,
    )

    genre = Genre(name="Road trip")
    anchor = card("Source", genres=[genre])
    local = card("Local", genres=[genre], local=True, content_rating="FSK 6", min_age=6)
    first = card("Download", availability_status=AvailabilityStatus.UNKNOWN)
    offer(first)
    blocked = card("Blocked", genres=[genre])
    offer(blocked, blocked=True)
    stale = [
        card(
            f"Stale {i}",
            availability_status=AvailabilityStatus.AVAILABLE,
            genres=[genre],
        )
        for i in range(10)
    ]
    for index, item in enumerate([anchor, blocked, *stale, first]):
        db_session.add(
            MediaExternalId(
                media_item=item, provider="tmdb", external_id=str(index + 1)
            )
        )
    db_session.add(local)
    await db_session.commit()
    monkeypatch.setattr(
        RecommendationService,
        "tmdb_similar_cached",
        AsyncMock(return_value=[str(index) for index in range(1, 14)]),
    )

    url = f"/api/media/{anchor.guid}/similar"
    page = await client.get(url, headers=user_headers, params={"limit": 2})
    assert page.status_code == 200, page.text
    rows = page.json()
    assert [(row["title"], row["availability_status"]) for row in rows] == [
        ("Download", "downloadable"),
        ("Local", "available"),
    ]
    assert rows[1]["content_rating"] == "FSK 6"
    assert rows[1]["min_age"] == 6
    # The read must not change any stale stored status or enqueue an import.
    assert first.availability_status == AvailabilityStatus.UNKNOWN
    await ListService(db_session).set_recommendation_hidden(test_user.guid, first, True)
    response = await client.get(url, headers=user_headers, params={"limit": 1})
    assert [row["title"] for row in response.json()] == ["Local"]


async def test_movie_collection_includes_unavailable_titles_and_uses_account_visibility(
    client, db_session, user_headers, test_user
):
    from streamarr.modules.metadata.models.media_translation import MediaItemTranslation

    def part(title, year=None, key=42, **kw):
        return card(
            title,
            min_age=kw.pop("min_age", 6),
            extra_data={"belongs_to_collection": {"id": key, "name": "Same name"}},
            release_date=datetime(year, 1, 1, tzinfo=UTC) if year else None,
            **kw,
        )

    test_user.ui_language = "de-DE"
    test_user.parental_max_age = 12
    anchor = part("Selected", 2004, local=True)
    earlier = part("Original", 2000, local=True)
    earlier.extra_data["belongs_to_collection"]["name"] = "Different locale"
    later = part("Sequel", 2008)
    offer(later)
    blocked = part("Bad link", 2010)
    offer(blocked, blocked=True)
    hidden = part("Not a recommendation", 2003, local=True)
    other = part("Same name, different series", 1999, key=43, local=True)
    db_session.add_all(
        [
            anchor,
            later,
            earlier,
            blocked,
            hidden,
            other,
            part("Unannounced", local=True),
            part("Age restricted", 2014, local=True, min_age=18),
            part("Unavailable", 2015, availability_status=AvailabilityStatus.AVAILABLE),
            part("Malformed", key="not-an-id", local=True),
            part("Wrong type", kind=MediaType.SHOWS, local=True),
        ]
    )
    await db_session.flush()
    db_session.add(
        MediaItemTranslation(
            media_item_guid=earlier.guid, language="de", title="Auftakt"
        )
    )
    await db_session.commit()
    await ListService(db_session).set_recommendation_hidden(
        test_user.guid, hidden, True
    )
    response = await client.get(
        f"/api/media/{anchor.guid}/collection", headers=user_headers
    )
    assert response.status_code == 200, response.text
    assert response.json()["name"] == "Same name"
    assert [
        (r["title"], r["availability_status"]) for r in response.json()["parts"]
    ] == [
        ("Auftakt", "available"),
        ("Not a recommendation", "available"),
        ("Selected", "available"),
        ("Sequel", "downloadable"),
        ("Bad link", "unknown"),
        ("Unavailable", "unknown"),
        ("Unannounced", "available"),
    ]


async def test_similar_shows_need_a_watchable_or_downloadable_child(
    client, db_session, user_headers, test_user, monkeypatch
):
    test_user.parental_max_age = 12
    genre = Genre(name="History")

    def series(name):
        return card(name, MediaType.SHOWS, min_age=6, genres=[genre])

    anchor = series("Anchor")
    other = series("Listed")
    restricted = series("Restricted")
    local = series("Library")
    season = card("Season", MediaType.SEASONS, parent=other)
    remote = card("Episode", MediaType.EPISODES, parent=season)
    offer(remote)
    db_session.add_all(
        [
            anchor,
            remote,
            series("Empty"),
            card(
                "Too old", MediaType.EPISODES, parent=restricted, local=True, min_age=18
            ),
            card("Local", MediaType.EPISODES, parent=local, local=True, min_age=6),
        ]
    )
    await db_session.commit()
    url = f"/api/media/{anchor.guid}/similar"
    response = await client.get(url, headers=user_headers)
    assert response.status_code == 200, response.text
    assert {row["title"]: row["availability_status"] for row in response.json()} == {
        "Listed": "downloadable",
        "Library": "available",
    }
    monkeypatch.setattr(
        "streamarr.modules.libraries.services.catalog_availability.instant_categories",
        AsyncMock(return_value=set()),
    )
    response = await client.get(url, headers=user_headers)
    assert [row["title"] for row in response.json()] == ["Library"]


async def test_similar_games_prefer_igdb_then_fill_with_available_genres(
    client, db_session, user_headers, test_user, monkeypatch
):
    from streamarr.integrations.igdb.provider import IGDB
    from streamarr.modules.media.models.media import MediaExternalId
    from streamarr.modules.metadata.jobs import game_identification

    test_user.parental_max_age = 12
    genre = Genre(name="Puzzle")

    def game(number, title, *, local=False, age=6, **kwargs):
        entry = card(title, MediaType.GAMES, local=local, min_age=age, **kwargs)
        db_session.add(
            MediaExternalId(media_item=entry, provider="igdb", external_id=str(number))
        )
        return entry

    anchor = game(1, "Anchor", genres=[genre])
    game(2, "Same game", local=True, extra_data={"igdb_edition_of": "1"})
    game(3, "Too old", local=True, age=18, genres=[genre])
    game(4, "Unavailable", availability_status=AvailabilityStatus.DOWNLOADABLE)
    game(5, "Base")
    installed = game(6, "Version", local=True, extra_data={"igdb_edition_of": "5"})
    first = game(7, "Offer")
    offer(first, "Offer.PC.Game")
    game(8, "By genre", genres=[genre], local=True)
    await db_session.commit()

    provider = IGDB("id", "secret", client=AsyncMock())
    provider.catalog_query = AsyncMock(
        return_value=[{"id": 1, "similar_games": [3, 4, 2, 1, 9999, 7, 5, 6, 7]}]
    )
    provider.close = AsyncMock()
    monkeypatch.setattr(
        game_identification, "configured_igdb", AsyncMock(return_value=provider)
    )
    url = f"/api/media/{anchor.guid}/similar"
    response = await client.get(url, headers=user_headers, params={"limit": 3})
    assert response.status_code == 200, response.text
    assert [(row["title"], row["availability_status"]) for row in response.json()] == [
        ("Offer", "downloadable"),
        ("Base", "available"),
        ("By genre", "available"),
    ]
    assert response.json()[1]["guid"] == str(installed.guid)
    await ListService(db_session).set_recommendation_hidden(test_user.guid, first, True)
    response = await client.get(url, headers=user_headers, params={"limit": 2})
    assert [row["title"] for row in response.json()] == ["Base", "By genre"]
    provider.catalog_query.assert_awaited_once_with(
        "games", "fields similar_games; where id = 1; limit 1;"
    )
    provider.close.assert_awaited_once()


async def test_similar_games_fall_back_when_provider_fails(
    client, db_session, user_headers, monkeypatch
):
    from streamarr.modules.media.models.media import MediaExternalId
    from streamarr.modules.metadata.jobs import game_identification

    genre = Genre(name="Arcade")
    anchor = card("Source", MediaType.GAMES, genres=[genre])
    db_session.add(
        MediaExternalId(media_item=anchor, provider="igdb", external_id="123")
    )
    db_session.add(card("Available", MediaType.GAMES, genres=[genre], local=True))
    await db_session.commit()
    provider = AsyncMock()
    provider.get_similar_game_ids.side_effect = TimeoutError
    monkeypatch.setattr(
        game_identification, "configured_igdb", AsyncMock(return_value=provider)
    )
    response = await client.get(
        f"/api/media/{anchor.guid}/similar", headers=user_headers
    )
    assert [row["title"] for row in response.json()] == ["Available"]
    provider.close.assert_awaited_once()


async def test_game_rows_use_enabled_platforms_and_store_bindings(db_session):
    from streamarr.modules.gaming.models.container_profile import ContainerProfile
    from streamarr.modules.settings.services.store import SettingsService

    store = ContainerProfile(
        name="private-steam",
        kind="launcher",
        launcher="steam",
        enabled=False,
        runner=ContainerProfile(
            name="private-linux", kind="linux", docker_image="test:linux"
        ),
        env={},
    )
    game = card(
        "Store", MediaType.GAMES, extra_data={"coordinator": {"profile": store.name}}
    )
    mixed, hidden, other = (
        card(name, MediaType.GAMES) for name in ("Both", "Hidden", "Other")
    )
    for entry in (mixed, hidden, other):
        entry.files.append(MediaFile(file_path=f"/games/snes/{entry.title}.sfc"))
    mixed.files.append(MediaFile(file_path="/games/n64/alternate.z64"))
    offer(other, "Example.PC.Game")
    db_session.add_all([store, game, mixed, hidden, other])
    await db_session.flush()
    await SettingsService(db_session).set(
        "plugin.games.allowed_platforms", ["pc", "n64"]
    )
    assert await selected(db_session, MediaType.GAMES, mode="local") == {"Both"}
    assert await selected(db_session, MediaType.GAMES, mode="releases") == {"Other"}
    store.enabled = True
    await db_session.flush()
    assert await selected(db_session, MediaType.GAMES) == {"Both", "Other", "Store"}


async def test_media_page_uses_catalog_sources_for_filtered_rows_and_totals(
    db_session, test_superuser, monkeypatch
):
    from streamarr.modules.libraries.services import catalog_availability
    from streamarr.modules.media.services.catalog_queries import media_page
    from streamarr.modules.users.services.permission import PermissionService

    db = db_session
    perms = await PermissionService(db).resolve_user_permissions(test_superuser.guid)
    show = card("Series", MediaType.SHOWS)
    season = card("Season", MediaType.SEASONS, parent=show)
    episode = card("Episode", MediaType.EPISODES, parent=season, local=True)
    album = card("Album", MediaType.ALBUMS)
    song = card("Song", MediaType.SONGS, parent=album, local=True)
    blocked = card("Failed")
    offer(blocked, blocked=True)
    blank = card("Blank")
    offer(blank, url=" ")
    ready = card("Ready")
    offer(ready)
    other = card("Excluded")
    offer(other)
    db.add_all([episode, song, blocked, blank, ready, other])
    await db.flush()
    resolve = AsyncMock(wraps=catalog_availability.download_sources)
    monkeypatch.setattr(catalog_availability, "download_sources", resolve)
    for kind, mode, expected, total, status in (
        (MediaType.SHOWS, "local", show, 1, AvailabilityStatus.AVAILABLE),
        (MediaType.ALBUMS, "local", album, 1, AvailabilityStatus.AVAILABLE),
        (MediaType.MOVIES, "releases", ready, 1, AvailabilityStatus.DOWNLOADABLE),
        (MediaType.MOVIES, "none", blank, 2, AvailabilityStatus.UNKNOWN),
    ):
        result = await media_page(
            db,
            test_superuser,
            perms,
            {
                "media_type": kind,
                "availability": mode,
                "catalog_filter": MediaItem.guid != other.guid,
            },
            page=1,
            per_page=1,
            order_by="title",
            order_desc=False,
        )
        assert (result.total, result.total_pages) == (total, total)
        assert [(row.guid, row.availability_status) for row in result.items] == [
            (expected.guid, status)
        ]
        resolve.assert_awaited_once()
        resolve.reset_mock()


@pytest.mark.parametrize(
    ("category", "kind"),
    [
        ("MOVIES", MediaType.MOVIES),
        ("SHOWS", MediaType.SHOWS),
        ("MUSIC", MediaType.ARTISTS),
        ("GAMES", MediaType.GAMES),
        ("BOOKS", MediaType.BOOKS),
    ],
)
async def test_visible_library_cards_use_the_same_language_and_book_format(
    db_session, test_superuser, category, kind
):
    from streamarr.modules.collections.routes.page_layouts import _render_layout_payload
    from streamarr.modules.collections.schemas.page_layout import (
        PageLayoutRead,
        PageSectionRead,
    )
    from streamarr.modules.metadata.models.media_translation import MediaItemTranslation
    from streamarr.modules.users.services.permission import PermissionService

    user = test_superuser
    user.ui_language = "de-DE"
    genre = Genre(id=42, name="Demo")
    author = card("Author", MediaType.AUTHORS) if kind == MediaType.BOOKS else None
    item = card(
        "Original",
        kind,
        parent=author,
        local=True,
        genres=[genre],
        poster_path="poster.jpg",
    )
    if author:
        item.files[0].file_path += ".m4b"
    db_session.add(item)
    db_session.add(
        MediaItemTranslation(
            media_item_guid=item.guid, language="de", title="Übersetzt"
        )
    )
    await db_session.flush()
    permissions = await PermissionService(db_session).resolve_user_permissions(
        user.guid
    )
    result = {}
    for section in (
        SectionType.LATEST_ITEMS,
        SectionType.ALL_GENRES,
        SectionType.GENRE,
        SectionType.DYNAMIC_SEARCH,
    ):
        layout = PageLayoutRead(
            guid=uuid4(),
            slug="home",
            name="Example",
            sections=[
                PageSectionRead(
                    guid=uuid4(), section_type=section, config={"genre_id": 42}
                )
            ],
        )
        response = await _render_layout_payload(
            db_session, layout, category, user, permissions, drop_empty=False
        )
        row = response["sections"][0]
        cards = row["rendered_items"] + [
            entry
            for group in row.get("rendered_genres") or []
            for entry in group["items"]
        ]
        result[section] = [
            (
                str(c.get("guid") or c.get("id")),
                c["title"],
                c.get("is_audiobook", False),
            )
            for c in cards
        ]
    assert result == {
        section: [(str(item.guid), "Übersetzt", kind == MediaType.BOOKS)]
        for section in result
    }
    assert item.title == "Original"


@pytest.mark.parametrize(
    ("content_type", "kind", "checks_games"),
    [
        ("movies", MediaType.MOVIES, False),
        ("episode", MediaType.EPISODES, False),
        ("song", MediaType.SONGS, False),
        ("music", MediaType.SONGS, False),
        ("book", MediaType.BOOKS, False),
        ("books", MediaType.AUDIOBOOK_CHAPTERS, False),
        ("games", MediaType.GAMES, True),
        (None, MediaType.GAMES, True),
    ],
)
async def test_continue_checks_only_the_requested_library(
    db_session, test_superuser, monkeypatch, content_type, kind, checks_games
):
    from streamarr.modules.libraries.services import catalog_availability
    from streamarr.modules.playback.models.viewing_history import ViewingHistory
    from streamarr.modules.playback.services.viewing_history import (
        ViewingHistoryService,
    )

    parent = card("Show", MediaType.SHOWS) if kind == MediaType.EPISODES else None
    item = card("Resume", kind, local=True, parent=parent, sequence_number=1)
    db_session.add(item)
    db_session.add(
        ViewingHistory(
            user_guid=test_superuser.guid,
            media_item_guid=item.guid,
            progress_seconds=60,
            progress_percentage=25,
        )
    )
    await db_session.commit()
    starts = AsyncMock(return_value=(set(), {item.guid}))
    monkeypatch.setattr(catalog_availability, "catalog_game_starts", starts)
    targets = await ViewingHistoryService(db_session).continue_targets(
        test_superuser, None, content_type, available_only=True
    )
    assert starts.await_count == int(checks_games)
    assert [t.guid for t in targets] == ([] if checks_games else [item.guid])
