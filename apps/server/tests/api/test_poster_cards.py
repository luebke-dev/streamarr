from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import event

from streamarr.integrations.tmdb.provider import TMDB
from streamarr.modules.acquisition.services.auto_download import AutoDownloadService
from streamarr.modules.artwork.jobs.poster_metadata import candidates, fill_missing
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
        loaded = await service.load_media_item(guid)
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
    selected = offers(item, "Film", resolution="1080p", is_dolby_vision=True)
    await db_session.commit()

    async def badge():
        return (await poster_badges(db_session, test_superuser, None, [item.guid]))[
            item.guid
        ]

    result = await badge()
    assert result["resolution"] == "1080p" and result["hdr"] is True
    service = AutoDownloadService(db_session)
    loaded = await service.load_media_item(str(item.guid))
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
    assert data[ids[0]]["resolution"] == "1080p"
    assert data[ids[0]]["hdr"] is False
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
        offers(episode, "DE", resolution="720p", languages=["de"])
        offers(episode, "EN", resolution="1080p", languages=["en"])
        offers(episode, "DE UHD", resolution="2160p", languages=["de"])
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
        "local": True,
        "hdr": True,
        "progress": 36,
        "min_age": 0,
        "content_rating": None,
    }
    assert not data[ids[1]]["local"]
    assert "progress" not in data[ids[1]]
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
        db_session, child, SimpleNamespace(allowed_libraries=["series"]), [show.guid]
    )
    assert restricted[show.guid]["local"] is False
    assert "progress" not in restricted[show.guid]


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
