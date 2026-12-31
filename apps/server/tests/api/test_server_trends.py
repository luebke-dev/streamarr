"""Visible trend cards combine public charts with anonymous server-wide starts."""

from collections import Counter
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy import select

from streamarr.modules.acquisition import tasks
from streamarr.modules.collections.models.list import ListItem
from streamarr.modules.collections.models.page_layout import (
    PageLayout,
    PageSection,
    SectionType,
)
from streamarr.modules.collections.routes.page_layouts import _render_layout_payload
from streamarr.modules.collections.services.list import ListService
from streamarr.modules.downloads.models.downloader import Downloader
from streamarr.modules.indexers.services.indexer import IndexerService
from streamarr.modules.media.models.media import (
    MediaExternalId,
    MediaFile,
    MediaItem,
    MediaRelease,
    MediaReleaseLink,
    MediaType,
)
from streamarr.modules.playback.models.viewing_history import ViewingHistory
from streamarr.modules.recommendations.services.trending import TrendingService
from streamarr.modules.users.services.permission import PermissionService

pytestmark = pytest.mark.asyncio


def title(name, kind=MediaType.GAMES, *, parent=None, file=True, **kwargs):
    item = MediaItem(
        title=name,
        guid=uuid4(),
        media_type=kind,
        parent=parent,
        poster_path="/poster.jpg",
        **kwargs,
    )
    if file:
        item.files.append(MediaFile(file_path=f"/test/{item.guid}"))
    return item


def edition(db, item, identifier, base=None):
    if base:
        item.extra_data = {"igdb_edition_of": str(base)}
    db.add(
        MediaExternalId(media_item=item, provider="igdb", external_id=str(identifier))
    )
    return item


def plays(db, viewer, item, count=1, *, days=1, confirmed=True):
    for i in range(count):
        start = datetime.now(UTC) - timedelta(days=days, minutes=i)
        db.add(
            ViewingHistory(
                guid=uuid4(),
                media_item=item,
                user_guid=viewer.guid,
                is_current=False,
                playback_id=uuid4() if confirmed else None,
                first_watched_at=start,
                last_watched_at=datetime.now(UTC),
                progress_seconds=60,
                is_completed=not confirmed,
            )
        )


async def render(
    db, user, media_type, limit=None, *, config=None, permissions=None, earlier=None
):
    hero = PageSection(
        section_type=SectionType.HERO_CAROUSEL,
        order_index=1,
        config={
            **({"max_items": limit} if limit is not None else {}),
            **(config or {}),
        },
    )
    layout = PageLayout(
        slug="home", name="Trends", sections=[earlier, hero] if earlier else [hero]
    )
    db.add(layout)
    await db.flush()
    if permissions is None:
        permissions = await PermissionService(db).resolve_user_permissions(user.guid)
    page = await _render_layout_payload(db, layout, media_type, user, permissions)
    return next(
        (
            row["rendered_items"]
            for row in page["sections"]
            if row["section_type"] == "hero_carousel"
        ),
        [],
    )


async def test_chart_prefers_ready_edition_then_fills_gaps_without_mutating_the_list(
    db_session,
    test_user,
    test_superuser,
):
    db = db_session
    root = edition(db, title("Quest", file=False), 1)
    installed = edition(db, title("Quest Enhanced", description="Installed"), 2, base=1)
    missing = title("No source", file=False)
    other = title("Second external")
    db.add_all([missing, other])
    plays(db, test_user, title("Only on server"), 7)
    plays(db, test_user, root, 6)
    plays(db, test_superuser, installed, 5)
    await db.commit()
    chart = [missing.guid, root.guid, installed.guid, other.guid]
    await TrendingService(db).save_ranking(MediaType.GAMES, chart)
    rows = await render(db, test_superuser, "GAMES", 3)
    assert [r["title"] for r in rows] == ["Quest", "Second external", "Only on server"]
    assert rows[0]["guid"] == str(installed.guid)
    assert rows[0]["description"] == "Installed"
    assert rows[0]["availability_status"] == "available"
    assert (
        list(
            await db.scalars(select(ListItem.item_guid).order_by(ListItem.order_index))
        )
        == chart
    )


async def test_server_totals_fold_editions_and_exclude_manual_and_old_events(
    db_session,
    test_user,
    test_superuser,
):
    db = db_session
    root = edition(db, title("Quest"), 1)
    alt = edition(db, title("Quest Enhanced"), 2, base=1)
    plays(db, test_superuser, root, 2)
    plays(db, test_user, alt, 2)
    plays(db, test_user, title("Runner up"), 3)
    plays(db, test_user, title("Old, resumed today"), 7, days=15)
    plays(db, test_user, title("Manually marked complete"), 8, confirmed=False)
    plays(db, test_user, title("Unavailable", file=False), 6)
    await db.commit()
    rows = await render(db, test_superuser, "GAMES", 2)
    assert [r["title"] for r in rows] == ["Quest", "Runner up"]
    assert all(
        not {"user_guid", "user", "started", "plays", "playback_id", "count", "latest"}
        & row.keys()
        for row in rows
    )


async def test_rankings_are_per_category_and_shared_across_users(
    db_session, test_user, test_superuser
):
    db = db_session
    movie = title("Provider", MediaType.MOVIES)
    db.add(movie)
    plays(db, test_superuser, title("Movie", MediaType.MOVIES), 7)
    plays(db, test_user, title("Game"), 2)
    for name in ("One", "Two"):
        show = title("Series " + name, MediaType.SHOWS, file=False)
        season = title("Season", MediaType.SEASONS, file=False, parent=show)
        plays(
            db,
            test_user,
            title("Episode", MediaType.EPISODES, parent=season),
            2 if name == "One" else 3,
        )
        if name == "One":
            plays(
                db,
                test_superuser,
                title("Episode two", MediaType.EPISODES, parent=season),
                2,
            )
    record = title("Album", MediaType.ALBUMS, file=False)
    for track in ("Track 1", "Track 2"):
        plays(db, test_user, title(track, MediaType.SONGS, parent=record), 2)
    await db.commit()
    await TrendingService(db).save_ranking(MediaType.MOVIES, [movie.guid])
    rows = await render(db, test_superuser, None)
    assert [r["title"] for r in rows[:6]] == [
        "Provider",
        "Series One",
        "Game",
        "Album",
        "Movie",
        "Series Two",
    ]
    assert rows[3]["media_type"] == "ALBUMS"
    assert {row["title"] for row in rows[6:]} == {"Track 1", "Track 2"}


async def test_trend_respects_viewer_gates_hidden_titles_and_rows_already_shown(
    db_session,
    test_user,
    test_superuser,
):
    db = db_session
    old = title("Over age", min_age=18)
    hidden = title("Opt out", min_age=6)
    safe = title("Visible", min_age=6)
    first = title("Reserved", min_age=6)
    for item in (
        old,
        hidden,
        safe,
        first,
        title("Wrong library", MediaType.MOVIES, min_age=0),
    ):
        plays(db, test_superuser, item)
    await db.commit()
    await TrendingService(db).save_ranking(
        MediaType.GAMES, [first.guid, old.guid, hidden.guid]
    )
    service = ListService(db)
    await service.set_recommendation_hidden(test_user.guid, hidden, True)
    allowed = await PermissionService(db).resolve_user_permissions(test_user.guid)
    allowed.allowed_libraries = ["games"]
    allowed.parental_max_age = 10
    earlier = PageSection(
        section_type=SectionType.LIST,
        order_index=0,
        config={"max_items": 1, "list_update_source": "trending_games"},
    )
    rows = await render(db, test_user, None, 2, permissions=allowed, earlier=earlier)
    assert [row["title"] for row in rows] == ["Visible"]


async def test_song_trends_precede_album_fallback_and_never_repeat(
    db_session, test_user, test_superuser
):
    db = db_session
    first = title("Played", MediaType.ALBUMS, file=False)
    plays(db, test_user, title("Track", MediaType.SONGS, parent=first))
    db.add(title("Newer", MediaType.ALBUMS))
    await db.commit()
    rows = await render(db, test_superuser, "MUSIC", 2)
    assert [row["title"] for row in rows] == ["Played", "Newer"]


async def test_lookup_only_missing_families_once_across_chart_and_playback(
    db_session,
    test_user,
    monkeypatch,
):
    from streamarr.modules.acquisition.services import search_dispatch
    from streamarr.modules.playback.services.availability import _maybe_trigger_search

    db = db_session
    lookup = AsyncMock()
    download = AsyncMock()
    monkeypatch.setattr(tasks.search_media_item_releases, "kiq", lookup)
    monkeypatch.setattr(tasks.auto_download_media_item, "kiq", download)
    monkeypatch.setattr(
        IndexerService, "get_active_indexers", AsyncMock(return_value=[object()])
    )
    missing = title("Missing", file=False)
    ready = title("Ready", file=False)
    ready.releases.append(
        MediaRelease(
            title="Ready PC",
            links=[MediaReleaseLink(link_type="nzb", link="https://example.invalid/")],
        )
    )
    recent = title(
        "Recent", file=False, last_searched_at=datetime.now(UTC) - timedelta(hours=1)
    )
    root = edition(db, title("Quest", file=False), 1)
    edition(db, title("Installed"), 2, base=1)
    installed = title("Local")
    db.add_all([missing, ready, recent, installed])
    await db.commit()
    service = TrendingService(db)
    chart = [
        missing.guid,
        ready.guid,
        recent.guid,
        root.guid,
        installed.guid,
        missing.guid,
    ]
    assert await service.search_missing_games(chart) == 0
    db.add(
        Downloader(
            guid=uuid4(),
            type="usenet_downloader",
            label="Test",
            host="http://usenet-downloader:3000",
        )
    )
    await db.commit()
    assert await service.search_missing_games(chart) == 1
    assert await service.search_missing_games(chart) == 0
    assert not await _maybe_trigger_search(db, missing, test_user.guid)
    ticket = lookup.await_args.kwargs["search_ticket"]
    lookup.assert_awaited_once_with(str(missing.guid), None, search_ticket=ticket)
    assert ticket and await search_dispatch.active(missing.guid)
    await search_dispatch.finished(missing.guid, ticket)
    assert not await search_dispatch.active(missing.guid)
    missing.last_searched_at = datetime.now(UTC) - timedelta(hours=25)
    await db.commit()
    assert await service.search_missing_games(chart) == 1
    await search_dispatch.finished(missing.guid, ticket)
    assert await search_dispatch.active(missing.guid)
    await search_dispatch.finished(
        missing.guid, lookup.await_args.kwargs["search_ticket"]
    )
    assert not await search_dispatch.active(missing.guid)
    download.assert_not_awaited()


async def test_old_indexer_hit_with_an_extra_word_is_not_a_game_offer(db_session):
    from streamarr.modules.gaming.services.game_releases import game_releases
    from streamarr.modules.indexers.models.indexer import Indexer

    db = db_session
    idx = Indexer(
        guid=uuid4(),
        type="newznab",
        host="https://example.invalid",
        label="Demo",
        api_key="",
    )
    item = title("Star Meadow", file=False)
    hits = [
        MediaRelease(
            title=f"{name}.PC",
            indexer=idx,
            links=[
                MediaReleaseLink(link_type="nzb", link="https://example.invalid/test")
            ],
        )
        for name in ("Star Meadow", "Star Blue Meadow", "Star Meadow II")
    ]
    item.releases.extend(hits)
    db.add(item)
    await db.commit()
    assert await game_releases(db, item.guid, link_types=frozenset({"nzb"})) == {
        "pc": {hits[0].guid}
    }


@pytest.mark.parametrize(
    ("category", "kind"),
    [
        ("MOVIES", MediaType.MOVIES),
        ("SHOWS", MediaType.SHOWS),
        ("GAMES", MediaType.GAMES),
        ("MUSIC", MediaType.ALBUMS),
        ("BOOKS", MediaType.BOOKS),
    ],
)
async def test_every_library_fills_ten_available_new_arrivals_in_order(
    db_session, test_superuser, category, kind
):
    db = db_session
    now = datetime.now(UTC)
    for i in range(13):
        db.add(title(f"Entry {i}", kind, created_at=now - timedelta(hours=i)))
    db.add(title("No source", kind, file=False, created_at=now + timedelta(seconds=2)))
    await db.commit()
    rows = await render(db, test_superuser, category)
    assert [row["title"] for row in rows] == [f"Entry {i}" for i in range(10)]


async def test_twenty_mixed_slots_redistribute_missing_types_and_skip_unavailable_games(
    db_session, test_superuser
):
    db = db_session
    for kind in (MediaType.MOVIES, MediaType.SHOWS, MediaType.GAMES, MediaType.ALBUMS):
        for i in range(8):
            db.add(title(f"{kind.value} {i}", kind))
    db.add(title("Only book", MediaType.BOOKS))
    db.add(title("No release", file=False))
    no_image = title("No image")
    no_image.poster_path = None
    db.add(no_image)
    await db.commit()
    rows = await render(db, test_superuser, None)
    assert len({row["guid"] for row in rows}) == len(rows) == 20
    assert Counter(row["media_type"] for row in rows) == {
        "MOVIES": 5,
        "SHOWS": 5,
        "GAMES": 5,
        "ALBUMS": 4,
        "BOOKS": 1,
    }
    assert not {"No release", "No image"}.intersection(row["title"] for row in rows)


async def test_recent_albums_from_hidden_artists_stay_hidden(db_session, test_user):
    db = db_session
    artist = title("Hidden", MediaType.ARTISTS, file=False)
    album = title("Skipped", MediaType.ALBUMS, parent=artist)
    db.add(title("Skipped track", MediaType.SONGS, parent=album))
    db.add(title("Shown", MediaType.ALBUMS))
    await db.commit()
    await ListService(db).set_recommendation_hidden(test_user.guid, artist, True)
    rows = await render(db, test_user, "MUSIC")
    assert [r["title"] for r in rows] == ["Shown"]


async def test_chapter_starts_rank_the_book_and_cards_never_expose_paths(
    db_session, test_user, test_superuser
):
    db = db_session
    book = title("Audio", MediaType.BOOKS, file=False)
    chapter = title("Intro", MediaType.AUDIOBOOK_CHAPTERS, parent=book)
    chapter.files[0].file_path += ".m4b"
    plays(db, test_user, chapter)
    db.add(title("Paper", MediaType.BOOKS))
    db.add(title("Audio flag", MediaType.BOOKS, extra_data={"format": "audiobook"}))
    await db.commit()
    rows = await render(db, test_superuser, "BOOKS")
    assert rows[0]["guid"] == str(book.guid)
    assert {row["title"]: row["is_audiobook"] for row in rows} == {
        "Audio": True,
        "Audio flag": True,
        "Paper": False,
    }
    assert "/test/" not in str(rows)


async def test_smaller_personal_limit_for_recent_titles(db_session, test_superuser):
    db = db_session
    db.add_all([title(str(i)) for i in range(7)])
    await db.commit()
    rows = await render(db, test_superuser, "GAMES", 3)
    assert len(rows) == 3


@pytest.mark.parametrize("kind", [None, "GAMES"])
async def test_only_hero_can_overlap_continue_including_live_hints(
    db_session, test_superuser, kind
):
    db = db_session
    played = title("Top game")
    live = title("Live")
    next_game = title("Recently added")
    other = title("Not in hero or Continue")
    db.add_all([played, live, next_game, other])
    entry = ViewingHistory(
        user_guid=test_superuser.guid,
        media_item=played,
        playback_id=uuid4(),
        is_current=True,
        progress_seconds=60,
        progress_percentage=25,
        first_watched_at=datetime.now(UTC) - timedelta(minutes=5),
        last_watched_at=datetime.now(UTC),
    )
    db.add(entry)
    layout = PageLayout(
        slug="home",
        name="Tests",
        sections=[
            PageSection(
                section_type=SectionType.HERO_CAROUSEL,
                order_index=0,
                config={"max_items": 2},
            ),
            PageSection(section_type=SectionType.LATEST_ITEMS, order_index=1),
            PageSection(section_type=SectionType.CONTINUE_WATCHING, order_index=2),
        ],
    )
    db.add(layout)
    await db.commit()
    await TrendingService(db).save_ranking(MediaType.GAMES, [live.guid])
    permissions = await PermissionService(db).resolve_user_permissions(
        test_superuser.guid
    )
    result = await _render_layout_payload(
        db,
        layout,
        kind,
        test_superuser,
        permissions,
        continuing=[live.guid, next_game.guid],
    )
    rows = {
        r["section_type"]: [i["title"] for i in r["rendered_items"]]
        for r in result["sections"]
    }
    assert rows["hero_carousel"] == ["Live", "Top game"]
    assert rows["latest_items"] == ["Not in hero or Continue"]


async def test_music_fills_remaining_places_with_available_songs_after_albums(
    db_session, test_superuser
):
    db = db_session
    album = title("First", MediaType.ALBUMS, file=False)
    for i in range(12):
        db.add(title(f"Track {i}", MediaType.SONGS, parent=album))
    db.add(title("Missing", MediaType.SONGS, file=False, parent=album))
    await db.commit()
    rows = await render(db, test_superuser, "MUSIC")
    assert len({row["guid"] for row in rows}) == 10
    assert rows[0]["title"] == "First"
    assert all(r["media_type"] == "SONGS" and r["title"] != "Missing" for r in rows[1:])
