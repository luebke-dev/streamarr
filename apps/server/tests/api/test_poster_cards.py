import runpy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import event

from streamarr.integrations.tmdb.provider import TMDB
from streamarr.modules.acquisition.services.auto_download import AutoDownloadService
from streamarr.modules.artwork.jobs.poster_metadata import candidates, fill_missing
from streamarr.modules.artwork.models.overlay import OverlayTemplate
from streamarr.modules.artwork.overlays.badges import poster_badges
from streamarr.modules.downloads.models.downloader import Downloader
from streamarr.modules.media.models.media import (
    MediaExternalId,
    MediaFile,
    MediaItem,
    MediaRelease,
    MediaReleaseLink,
    MediaType,
)
from streamarr.modules.playback.models.viewing_history import ViewingHistory
from streamarr.modules.settings.services.store import SettingsService


@pytest.fixture(autouse=True)
async def poster_templates(db_session):
    migration = runpy.run_path(
        str(
            Path(__file__).parents[2]
            / "migrations/versions/overlay003_library_badges.py"
        )
    )
    db_session.add_all(
        OverlayTemplate(**template, is_system=True)
        for template in migration["_badges"]()
    )
    await db_session.flush()


@pytest.fixture
async def offers(db_session, monkeypatch):
    db_session.add(
        Downloader(type="usenet_downloader", label="Test", host="http://test.invalid")
    )
    search = AsyncMock()
    queue = AsyncMock()
    monkeypatch.setattr(
        "streamarr.modules.acquisition.services.release_search.ReleaseSearchService.search_and_store_releases",
        search,
    )
    monkeypatch.setattr(AutoDownloadService, "queue_plan", queue)

    def add(
        item, title, *, transport="nzb", url="https://test.invalid/release", **metadata
    ):
        release = MediaRelease(
            media_item=item,
            title=title,
            release_metadata=metadata or None,
            links=[MediaReleaseLink(link=url, link_type=transport)],
        )
        db_session.add(release)
        return release

    yield add
    search.assert_not_awaited()
    queue.assert_not_awaited()


async def test_badges_preview_the_play_choice_including_favorites_and_format_rules(
    client, user_headers, test_user, db_session, offers
):
    await SettingsService(db_session).set_many(
        {
            "quality.profile.movies": {
                "items": [{"id": "webdl-2160p"}, {"id": "webdl-1080p"}],
                "formats": [
                    {"name": "Required", "contains": "preferred", "required": True}
                ],
            },
            "quality.profile.favorites.movies": {"items": [{"id": "webdl-2160p"}]},
        }
    )
    movie = MediaItem(title="Movie", media_type=MediaType.MOVIES)
    favorite = MediaItem(
        title="Favorite",
        media_type=MediaType.MOVIES,
        monitored=True,
        monitored_source="favorite",
    )
    rejected = MediaItem(title="Rejected", media_type=MediaType.MOVIES)
    for item in (movie, favorite, rejected):
        offers(item, "Title.1080p.WEB-DL.REPACK")
    for item in (movie, favorite):
        offers(item, "Title.preferred.2160p.WEB-DL.HDR")
        offers(item, "Title.preferred.1080p.WEB-DL")
    await db_session.commit()
    ids = [str(x.guid) for x in (movie, favorite, rejected)]
    response = await client.post("/api/overlays/badges", json=ids, headers=user_headers)
    assert response.status_code == 200
    data = response.json()
    assert data[ids[0]] == {
        "content_rating": None,
        "min_age": None,
        "local": False,
        "downloadable": True,
        "resolution": "1080p",
        "hdr": False,
    }
    assert data[ids[1]]["resolution"] == "4K"
    assert data[ids[1]]["hdr"] is True
    assert "downloadable" not in data[ids[2]]
    assert "resolution" not in data[ids[2]]
    assert "test.invalid" not in response.text and "preferred" not in response.text
    service = AutoDownloadService(db_session)
    for guid, expected in zip(ids, ("1080p", "2160p", None), strict=True):
        loaded = await service.selection.load_media_item(guid)
        plan = await service.plan_release(
            loaded, str(test_user.guid), search_missing=False
        )
        if expected is None:
            assert plan is None
        else:
            assert expected in plan.release.title


async def test_badges_ignore_incompatible_links_and_keep_the_actual_file(
    db_session, test_superuser, offers
):
    item = MediaItem(title="Film", media_type=MediaType.MOVIES)
    offers(item, "Film.2160p.HDR.WEB-DL", transport="magnet")
    offers(item, "Film.2160p.HDR.WEB-DL", url="  ")
    offers(item, "Film.2160p.HDR.WEB-DL").links[0].blacklisted_reason = "bad"
    offers(item, "Film.2160p.HDR.WEB-DL").blacklisted_reason = "bad"
    # This is a different file from the two failed copies of the 2160p source.
    selected = offers(
        item,
        "Film",
        url="https://test.invalid/hd",
        resolution="1080p",
        is_dolby_vision=True,
    )
    await db_session.commit()

    async def badge():
        return (await poster_badges(db_session, test_superuser, None, [item.guid]))[
            item.guid
        ]

    result = await badge()
    assert result["resolution"] == "1080p" and result["hdr"] is True
    service = AutoDownloadService(db_session)
    loaded = await service.selection.load_media_item(str(item.guid))
    plan = await service.plan_release(loaded, None, search_missing=False)
    assert plan.release.guid == selected.guid
    await SettingsService(db_session).set(
        "plugin.movies.enable_on_demand_downloads", False
    )
    assert "downloadable" not in await badge()
    await SettingsService(db_session).set(
        "plugin.movies.enable_on_demand_downloads", True
    )
    db_session.add(
        MediaFile(media_item_guid=item.guid, height=720, file_path="/local.mkv")
    )
    await db_session.flush()
    result = await badge()
    assert result["local"] is True and "downloadable" not in result
    assert result["resolution"] == "720p" and result["hdr"] is False


async def test_series_badges_rank_each_visible_episode_and_keep_hdr_with_its_source(
    db_session, test_user, offers
):
    show = MediaItem(title="Show", media_type=MediaType.SHOWS, min_age=6)
    season = MediaItem(title="Season", media_type=MediaType.SEASONS, parent=show)
    episode = MediaItem(title="First", media_type=MediaType.EPISODES, parent=season)
    other = MediaItem(title="Second", media_type=MediaType.EPISODES, parent=show)
    hidden = MediaItem(
        title="Third", media_type=MediaType.EPISODES, parent=season, min_age=16
    )
    offers(episode, "E1.720p.WEB-DL.HDR")
    offers(episode, "E1.1080p.WEB-DL")
    offers(other, "E2.1080p.WEB-DL")
    offers(hidden, "E3.2160p.WEB-DL.HDR")
    await SettingsService(db_session).set_many(
        {
            "quality.profile.shows": {
                "items": [
                    {"id": "webdl-1080p"},
                    {"id": "webdl-720p"},
                    {"id": "webdl-2160p"},
                ]
            },
        }
    )
    child = SimpleNamespace(
        guid=test_user.guid, is_superuser=False, parental_max_age=12
    )
    permissions = SimpleNamespace(allowed_libraries=["series"])
    ids = [x.guid for x in (show, season, episode, other, hidden)]
    db_session.expunge_all()
    data = await poster_badges(db_session, child, permissions, ids)
    assert ids[-1] not in data
    assert data[ids[0]]["resolution"] == "720p"
    assert data[ids[0]]["resolution_counts"] == {"720p": 1, "1080p": 1}
    assert data[ids[0]]["hdr"] is True
    for guid in ids[1:3]:
        assert data[guid]["resolution"] == "720p"
        assert data[guid]["hdr"] is True
    assert data[ids[3]]["resolution"] == "1080p"
    assert not await poster_badges(
        db_session, child, SimpleNamespace(allowed_libraries=[]), ids
    )


async def test_badges_batch_assignment_and_language_checks_without_per_poster_queries(
    db_session, test_superuser, offers
):
    shows = []
    for i in range(32):
        show = MediaItem(title=f"Selected {i}", media_type=MediaType.SHOWS)
        season = MediaItem(title="Season", media_type=MediaType.SEASONS, parent=show)
        episode = MediaItem(title="First", media_type=MediaType.EPISODES, parent=season)
        offers(episode, "DE.WEB-DL", resolution="720p", languages=["de"])
        offers(episode, "EN.WEB-DL", resolution="1080p", languages=["en"])
        offers(episode, "DE.UHD.WEB-DL", resolution="2160p", languages=["de"])
        shows.append(show)
    await SettingsService(db_session).set_many(
        {
            "automation.media_policy": {
                "assignments": [
                    {
                        "category": "SHOWS",
                        "contains": "Selected",
                        "profile": "favorites",
                        "tag": "T",
                    }
                ]
            },
            "quality.profile.favorites.shows": {
                "items": [{"id": "webdl-720p"}, {"id": "webdl-1080p"}]
            },
            "plugin.shows.allowed_languages": ["de"],
        }
    )
    guids = [show.guid for show in shows]
    db_session.expunge_all()
    queries = []
    engine = db_session.get_bind()

    def count(_conn, _cursor, statement, *_args):
        queries.append(statement)

    event.listen(engine, "before_cursor_execute", count)
    try:
        single = await poster_badges(db_session, test_superuser, None, guids[:1])
        first = len(queries)
        queries.clear()
        data = await poster_badges(db_session, test_superuser, None, guids)
    finally:
        event.remove(engine, "before_cursor_execute", count)
    assert len(queries) <= first
    assert len(data) == 32
    assert data[guids[0]] == single[guids[0]]
    assert {row["resolution"] for row in data.values()} == {"720p"}


async def test_badges_keep_assignments_per_title_and_reload_rules_next_batch(
    db_session, test_superuser, offers
):
    movie = MediaItem(title="Selected film", media_type=MediaType.MOVIES)
    selected = MediaItem(title="Selected show", media_type=MediaType.SHOWS)
    standard = MediaItem(title="Other show", media_type=MediaType.SHOWS)
    for item in (movie, selected, standard):
        source = (
            item
            if item is movie
            else MediaItem(title="First", media_type=MediaType.EPISODES, parent=item)
        )
        for quality in ("720p", "1080p", "2160p"):
            offers(source, f"Source.{quality}.WEB-DL", resolution=quality)
    settings = SettingsService(db_session)
    await settings.set_many(
        {
            "automation.media_policy": {
                "assignments": [
                    {
                        "category": "SHOWS",
                        "contains": "Selected",
                        "profile": "favorites",
                        "tag": "T",
                    }
                ]
            },
            "quality.profile.movies": {"items": [{"id": "webdl-2160p"}]},
            "quality.profile.shows": {"items": [{"id": "webdl-720p"}]},
            "quality.profile.favorites.shows": {"items": [{"id": "webdl-1080p"}]},
        }
    )
    guids = [movie.guid, selected.guid, standard.guid]
    db_session.expunge_all()

    async def resolutions():
        data = await poster_badges(db_session, test_superuser, None, guids)
        return [data[guid]["resolution"] for guid in guids]

    assert await resolutions() == ["4K", "1080p", "720p"]
    await settings.set("automation.media_policy", {})
    assert await resolutions() == ["4K", "720p", "720p"]


async def test_badges_require_a_known_source_for_a_webdl_only_profile(
    db_session, test_superuser, offers
):
    await SettingsService(db_session).set(
        "quality.profile.movies", {"items": [{"id": "webdl-1080p"}]}
    )
    unknown = MediaItem(title="Unknown", media_type=MediaType.MOVIES)
    known = MediaItem(title="Known", media_type=MediaType.MOVIES)
    offers(unknown, "Unknown.1080p", resolution="1080p")
    offers(known, "Known.1080p", resolution="1080p", source="web-dl")
    await db_session.commit()

    data = await poster_badges(
        db_session, test_superuser, None, [unknown.guid, known.guid]
    )
    assert "resolution" not in data[unknown.guid]
    assert "downloadable" not in data[unknown.guid]
    assert data[known.guid]["resolution"] == "1080p"
    assert data[known.guid]["downloadable"] is True


async def test_badges_batch_history_is_private_and_series_selects_best_file(
    client, user_headers, test_user, test_user2, db_session
):
    show = MediaItem(title="Show", media_type=MediaType.SHOWS, min_age=0)
    movie = MediaItem(title="Film", media_type=MediaType.MOVIES)
    db_session.add_all([show, movie])
    await db_session.flush()
    season = MediaItem(title="S1", media_type=MediaType.SEASONS, parent_guid=show.guid)
    db_session.add(season)
    await db_session.flush()
    ep = MediaItem(title="E1", media_type=MediaType.EPISODES, parent_guid=season.guid)
    db_session.add(ep)
    await db_session.flush()
    db_session.add_all(
        [
            MediaFile(media_item_guid=ep.guid, file_path="/sd", height=480),
            MediaFile(
                media_item_guid=ep.guid,
                file_path="/hd",
                height=2160,
                probe_data='{"video_streams":[{"color_transfer":"smpte2084"}]}',
            ),
            ViewingHistory(
                user_guid=test_user.guid,
                media_item_guid=ep.guid,
                progress_percentage=36,
            ),
            ViewingHistory(
                user_guid=test_user2.guid,
                media_item_guid=movie.guid,
                progress_percentage=99,
            ),
        ]
    )
    await db_session.commit()
    ids = [str(show.guid), str(movie.guid)]
    response = await client.post("/api/overlays/badges", json=ids, headers=user_headers)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data[ids[0]] == {
        "resolution": "4K",
        "resolution_counts": {"4K": 1},
        "local": True,
        "hdr": True,
        "progress": 36,
        "min_age": 0,
        "content_rating": None,
    }
    assert not data[ids[1]]["local"]
    assert "progress" not in data[ids[1]]
    native = await client.post(
        "/api/overlays/badges?include_parts=true",
        json=ids + [str(season.guid), str(ep.guid)],
        headers=user_headers,
    )
    assert native.is_success
    counts = native.json()
    assert counts[ids[0]]["part_count"] == 1
    assert counts[str(season.guid)]["part_count"] == 1
    assert "part_count" not in counts[str(ep.guid)]
    assert "part_count" not in counts[ids[1]]
    assert "no-store" in response.headers["cache-control"]
    assert not await poster_badges(
        db_session, test_user, SimpleNamespace(allowed_libraries=[]), [show.guid]
    )
    assert (
        await client.post("/api/overlays/badges", json=ids * 33, headers=user_headers)
    ).status_code == 422

    season.min_age = 16
    await db_session.flush()
    child = SimpleNamespace(
        guid=test_user.guid, is_superuser=False, parental_max_age=12
    )
    restricted = await poster_badges(
        db_session,
        child,
        SimpleNamespace(allowed_libraries=["series"]),
        [show.guid],
        include_parts=True,
    )
    assert restricted[show.guid]["local"] is False
    assert "progress" not in restricted[show.guid]
    assert "part_count" not in restricted[show.guid]


async def test_device_totals_cover_whole_albums_and_direct_episodes(
    db_session, test_superuser
):
    artist = MediaItem(title="Artist", media_type=MediaType.ARTISTS)
    album = MediaItem(title="Album", media_type=MediaType.ALBUMS, parent=artist)
    show = MediaItem(title="Series", media_type=MediaType.SHOWS)
    db_session.add_all(
        [
            artist,
            album,
            show,
            MediaItem(title="A", media_type=MediaType.SONGS, parent=album),
            MediaItem(title="B", media_type=MediaType.SONGS, parent=album),
            MediaItem(title="C", media_type=MediaType.EPISODES, parent=show),
        ]
    )
    await db_session.flush()
    guids = [artist.guid, album.guid, show.guid]
    badges = await poster_badges(
        db_session, test_superuser, None, guids, include_parts=True
    )
    assert [badges[guid]["part_count"] for guid in guids] == [2, 2, 1]
    await SettingsService(db_session).set("overlays.enabled", False)
    disabled = await poster_badges(
        db_session, test_superuser, None, guids, include_parts=True
    )
    assert all("part_count" not in badge for badge in disabled.values())


async def test_missing_artwork_preserves_custom_fields_and_uses_local_language(
    db_session,
):
    item = MediaItem(
        title="Movie",
        media_type=MediaType.MOVIES,
        poster_path="/manual.jpg",
        extra_data={"locked_fields": ["backdrop_path"]},
    )
    db_session.add(item)
    await db_session.flush()
    db_session.add(MediaExternalId(media_item=item, provider="tmdb", external_id="123"))
    await db_session.flush()
    assert (await db_session.execute(candidates())).one().guid == item.guid
    provider = TMDB(api_key="test", language="de-DE")
    provider._request = AsyncMock(
        return_value={
            "id": 123,
            "poster_path": "/new.jpg",
            "backdrop_path": "/new.jpg",
            "images": {
                "logos": [
                    {"iso_639_1": "en", "file_path": "/en.png"},
                    {"iso_639_1": "de", "file_path": "/de.png"},
                ]
            },
            "release_dates": {
                "results": [
                    {"iso_3166_1": "DE", "release_dates": [{"certification": "12"}]}
                ]
            },
        }
    )
    try:
        values = await provider.poster_metadata("123", False)
        assert set(fill_missing(item, values)) == {
            "logo_path",
            "content_rating",
            "min_age",
        }
        assert item.min_age == 12
        assert item.extra_data["logo_path"] == "/de.png"
        assert item.poster_path == "/manual.jpg"
        assert item.backdrop_path is None
        assert not fill_missing(item, values)
        assert not await provider.poster_metadata("987", False)
    finally:
        await provider.close()


async def test_poster_warmup_limits_requests_and_skips_recent_checks(
    db_session, monkeypatch
):
    from contextlib import asynccontextmanager

    from streamarr.modules.artwork.jobs import poster_metadata as job

    @asynccontextmanager
    async def session():
        yield db_session

    class Cache:
        def __init__(self):
            self.keys = set()

        async def mget(self, keys):
            return [key in self.keys for key in keys]

        async def set(self, key, value, *, ex, nx=False):
            if nx and key in self.keys:
                return False
            self.keys.add(key)
            return True

        async def aclose(self):
            pass

    cache = Cache()
    monkeypatch.setattr(job, "sessionmanager", SimpleNamespace(session=session))
    monkeypatch.setattr(job, "get_locale", AsyncMock(return_value="de-DE"))
    monkeypatch.setattr(job, "get_tmdb_api_key", AsyncMock(return_value="test"))
    monkeypatch.setattr(job, "Redis", SimpleNamespace(from_url=lambda _: cache))
    monkeypatch.setattr(
        "streamarr.infrastructure.cache.control.clear_rendered_layout_cache",
        AsyncMock(),
    )
    request = AsyncMock(return_value={"logo_path": "/new.png"})
    monkeypatch.setattr(job.TMDB, "poster_metadata", request)
    for i in range(2):
        item = MediaItem(title=str(i), media_type=MediaType.MOVIES)
        db_session.add(item)
        await db_session.flush()
        db_session.add(
            MediaExternalId(media_item=item, provider="tmdb", external_id=str(i + 1))
        )
    await db_session.commit()
    assert await job.complete_posters(0) == 0
    assert await job.complete_posters(1) == 1
    assert await job.complete_posters(1) == 1
    assert await job.complete_posters(1) == 0
    assert request.await_count == 2


async def test_series_mode_keeps_one_vote_per_episode_including_local_files(
    db_session, test_superuser, offers
):
    show = MediaItem(title="Show", media_type=MediaType.SHOWS)
    season = MediaItem(title="S1", media_type=MediaType.SEASONS, parent=show)
    episodes = [
        MediaItem(title=str(i), media_type=MediaType.EPISODES, parent=season)
        for i in range(5)
    ]
    db_session.add_all(episodes)
    await db_session.flush()
    # Two local 1080p episodes. Duplicate copies, extra offers, an unlabelled
    # source and a matching full-season pack must not sway the vote.
    for i, episode in enumerate(episodes[:2]):
        for height in (720, 1080):
            db_session.add(
                MediaFile(
                    media_item_guid=episode.guid,
                    file_path=f"/e{i}.{height}p.mkv",
                    height=height,
                )
            )
        offers(episode, f"E{i}.2160p.WEB-DL.HDR")
    offers(episodes[2], "E3.1080p.WEB-DL")
    for i in range(6):
        offers(episodes[3], f"E4.2160p.HDR.WEB-DL.{i}")
    offers(episodes[4], "Unlabelled")
    offers(season, "Season.2160p.HDR.WEB-DL")
    await db_session.flush()
    result = await poster_badges(
        db_session, test_superuser, None, [show.guid, season.guid, episodes[3].guid]
    )
    for key in (show.guid, season.guid):
        badge = result[key]
        assert badge["resolution"] == "1080p" and not badge["hdr"]
        assert badge["resolution_counts"] == {"1080p": 3, "4K": 1}
        assert badge["local"] and badge["downloadable"]
    assert result[episodes[3].guid]["resolution"] == "4K"
    assert "resolution_counts" not in result[episodes[3].guid]


async def test_library_switches_filter_each_field_and_protect_age(
    db_session, test_superuser, client, admin_headers, user_headers
):
    from streamarr.modules.artwork.jobs.overlay import _scoped_media_types
    from streamarr.modules.artwork.models.overlay import OverlayTarget

    response = await client.get("/api/overlays", headers=admin_headers)
    assert response.status_code == 200
    fields = {(t["media_scope"], t["badge"]): t["guid"] for t in response.json()}
    assert len(fields) == 24
    assert {scope for scope, _ in fields} == {
        "MOVIE",
        "SHOW",
        "MUSIC",
        "GAME",
        "BOOK",
        "AUDIOBOOK",
    }
    assert not await _scoped_media_types(db_session, OverlayTarget.POSTER)
    for scope, field in [
        ("MOVIE", "availability"),
        ("MOVIE", "age"),
        ("MOVIE", "progress"),
        ("AUDIOBOOK", "format"),
    ]:
        url = "/api/overlays/" + fields[(scope, field)]
        assert (
            await client.patch(url, headers=user_headers, json={"enabled": False})
        ).status_code == 403
        assert (
            await client.patch(url, headers=admin_headers, json={"name": "Invalid"})
        ).status_code == 422
        assert (
            await client.patch(url, headers=admin_headers, json={"enabled": False})
        ).is_success
    items = {}
    for kind, suffix in [
        (MediaType.MOVIES, "mkv"),
        (MediaType.GAMES, "rom"),
        (MediaType.SONGS, "flac"),
        (MediaType.BOOKS, "epub"),
        (MediaType.BOOKS, "m4b"),
    ]:
        item = MediaItem(title=suffix, media_type=kind, min_age=6)
        db_session.add(item)
        await db_session.flush()
        db_session.add(
            MediaFile(
                media_item_guid=item.guid, file_path=f"/local.{suffix}", height=1080
            )
        )
        db_session.add(
            ViewingHistory(
                user_guid=test_superuser.guid,
                media_item_guid=item.guid,
                progress_percentage=25,
            )
        )
        items[suffix] = item.guid
    await db_session.flush()
    values = await poster_badges(db_session, test_superuser, None, list(items.values()))
    assert values[items["mkv"]] == {
        "hide_age": True,
        "resolution": "1080p",
        "hdr": False,
    }
    assert values[items["flac"]]["format"] == "FLAC"
    assert values[items["flac"]]["progress"] == 25
    assert "resolution" not in values[items["flac"]]
    assert values[items["epub"]]["format"] == "EPUB"
    assert "format" not in values[items["m4b"]]
    assert values[items["rom"]] == {"content_rating": None, "min_age": 6, "local": True}
    await SettingsService(db_session).set_many({"overlays.enabled": False})
    off = await poster_badges(db_session, test_superuser, None, list(items.values()))
    assert all(value == {"hide_age": True} for value in off.values())


async def test_continue_card_templates_and_poster_switches_are_independent(
    db_session, client, admin_headers, user_headers
):
    from sqlalchemy import select

    migration = runpy.run_path(
        str(
            Path(__file__).parents[2]
            / "migrations/versions/overlay004_continue_cards.py"
        )
    )
    existing = await db_session.execute(
        select(
            OverlayTemplate.media_scope, OverlayTemplate.badge, OverlayTemplate.enabled
        ).order_by(OverlayTemplate.media_scope, OverlayTemplate.z_order)
    )
    copies = [
        OverlayTemplate(**entry, is_system=True)
        for entry in migration["_continue_badges"](
            (scope.value, field, enabled) for scope, field, enabled in existing
        )
    ]
    db_session.add_all(copies)
    movie = MediaItem(title="Movie", media_type=MediaType.MOVIES, min_age=6)
    book = MediaItem(title="Book", media_type=MediaType.BOOKS)
    db_session.add_all([movie, book])
    await db_session.commit()
    assert len(copies) == 33
    templates = (await client.get("/api/overlays", headers=admin_headers)).json()
    fields = {
        (row["media_scope"], row["badge"]): row["guid"]
        for row in templates
        if row["continue_card"]
    }
    assert len(fields) == 33
    assert {scope for scope, field in fields if field == "live_preview"} == {
        "MOVIE",
        "SHOW",
        "GAME",
    }
    assert ("GAME", "progress") not in fields
    assert ("AUDIOBOOK", "format") in fields

    async def badges(continue_card=True):
        response = await client.post(
            "/api/overlays/badges",
            params={"continue_card": continue_card},
            json=[str(movie.guid), str(book.guid)],
            headers=user_headers,
        )
        assert (
            response.status_code == 200
            and "no-store" in response.headers["cache-control"]
        )
        return response.json()

    current = (await badges())[str(movie.guid)]
    assert current["live_preview"] and current["show_year"] and current["show_progress"]
    assert current["min_age"] == 6 and "local" in current
    for field in ("live_preview", "progress", "age", "availability", "year"):
        url = "/api/overlays/" + fields["MOVIE", field]
        change = {"enabled": False}
        assert (
            await client.patch(url, headers=user_headers, json=change)
        ).status_code == 403
        assert (
            await client.patch(url, headers=admin_headers, json=change)
        ).status_code == 200
    updated = await badges()
    assert updated[str(movie.guid)] == {
        "hide_age": True,
        "show_progress": False,
        "live_preview": False,
        "show_year": False,
    }
    assert (
        updated[str(book.guid)]["show_year"]
        and updated[str(book.guid)]["show_progress"]
    )
    assert not updated[str(book.guid)]["live_preview"]
    normal = (await badges(False))[str(movie.guid)]
    assert "show_year" not in normal
    assert "local" in normal and normal["min_age"] == 6


async def test_game_clocks_follow_each_layout_and_global_switch(
    db_session, test_superuser
):
    migration = runpy.run_path(
        str(Path(__file__).parents[2] / "migrations/versions/overlay005_game_clocks.py")
    )
    clocks = [
        OverlayTemplate(**entry, media_scope="GAME", is_system=True)
        for entry in migration["_clocks"]()
    ]
    game = MediaItem(media_type=MediaType.GAMES, title="Example game", min_age=0)
    db_session.add_all([game, *clocks])
    await db_session.flush()

    async def clock_flags(continuing):
        data = await poster_badges(
            db_session, test_superuser, None, [game.guid], continue_card=continuing
        )
        return data[game.guid].get("show_play_time", False), data[game.guid].get(
            "show_parking", False
        )

    assert await clock_flags(False) == (False, False)
    assert await clock_flags(True) == (True, True)
    for clock in clocks:
        if clock.badge == "play_time":
            clock.enabled = not clock.enabled
    await db_session.flush()
    assert await clock_flags(False) == (True, False)
    assert await clock_flags(True) == (False, True)
    await SettingsService(db_session).set("overlays.enabled", False)
    assert await clock_flags(True) == (False, False)
    assert await clock_flags(False) == (False, False)


async def test_preview_policy_only_on_system_switch(
    client, preview_switches, admin_headers, user_headers, db_session
):
    template = preview_switches["GAME"]
    url = "/api/overlays/" + str(template.guid)
    options = {
        "card": "still",
        "hero": "live",
        "card_fps": 3,
        "link": "off",
        "hero_width": 1920,
    }
    assert (
        await client.patch(url, json={"preview": options}, headers=user_headers)
    ).status_code == 403
    for invalid in [
        None,
        {"card": "hidden"},
        {"hero_width": 3840},
        {"interval_seconds": 1},
        {"hero_fps": 60},
        {"secret": True},
    ]:
        assert (
            await client.patch(url, json={"preview": invalid}, headers=admin_headers)
        ).status_code == 422
    saved = await client.patch(url, json={"preview": options}, headers=admin_headers)
    assert saved.status_code == 200, saved.text
    assert saved.json()["preview"] == {
        **options,
        "hero_fps": 30,
        "link_fps": 12,
        "parked": "live",
        "interval_seconds": 10,
    }
    other = OverlayTemplate(name="Custom", is_system=False)
    db_session.add(other)
    await db_session.commit()
    result = await client.patch(
        "/api/overlays/" + str(other.guid),
        json={"preview": options},
        headers=admin_headers,
    )
    assert result.status_code == 422


async def test_live_hero_matches_only_its_own_movie_or_episode_tree(
    client, db_session, preview_switches, user_headers
):
    show = MediaItem(title="Show", media_type=MediaType.SHOWS)
    season = MediaItem(title="Season", media_type=MediaType.SEASONS, parent=show)
    episode = MediaItem(title="Episode", media_type=MediaType.EPISODES, parent=season)
    movie = MediaItem(title="Film", media_type=MediaType.MOVIES)
    other = MediaItem(title="Other", media_type=MediaType.EPISODES)
    db_session.add_all([show, season, episode, movie, other])
    preview_switches["SHOW"].preview = {
        "hero": "live",
        "link": "still",
        "interval_seconds": 30,
    }
    preview_switches["MOVIE"].preview = {"hero": "off"}
    await db_session.commit()

    async def lookup(parent):
        response = await client.post(
            "/api/overlays/badges",
            params={"preview_for": str(parent.guid)},
            headers={**user_headers, "X-Streamarr-Remote": "1"},
            json=[str(item.guid) for item in [movie, episode, other]],
        )
        assert response.status_code == 200
        return response.json()

    for parent in (show, season, episode):
        data = await lookup(parent)
        assert data == {
            str(episode.guid): {
                "scene_preview": {"hero": "still", "card": "still", "interval": 30}
            }
        }
    assert await lookup(movie) == {}


async def test_series_resolution_counts_cropped_videos_once(db_session, test_superuser):
    show = MediaItem(title="Series", media_type=MediaType.SHOWS)
    season = MediaItem(title="Season", media_type=MediaType.SEASONS, parent=show)
    episodes = []
    for i, (width, height) in enumerate([(1920, 960), (1920, 800), (3840, 2080)]):
        episode = MediaItem(title=str(i), media_type=MediaType.EPISODES, parent=season)
        episodes.append(episode)
        db_session.add(
            MediaFile(
                media_item=episode, file_path=f"/e{i}.mkv", width=width, height=height
            )
        )
    await db_session.flush()
    keys = [show.guid, season.guid, episodes[0].guid, episodes[-1].guid]
    result = await poster_badges(db_session, test_superuser, None, keys)
    for guid in keys[:2]:
        assert result[guid]["resolution_counts"] == {"1080p": 2, "4K": 1}
        assert result[guid]["resolution"] == "1080p"
    assert result[keys[2]]["resolution"] == "1080p"
    assert result[keys[3]]["resolution"] == "4K"
