from types import SimpleNamespace
from unittest.mock import AsyncMock

from streamarr.integrations.tmdb.provider import TMDB
from streamarr.modules.media.models.media import MediaExternalId, MediaFile, MediaItem, MediaType
from streamarr.modules.playback.models.viewing_history import ViewingHistory
from streamarr.modules.artwork.overlays.badges import poster_badges
from streamarr.modules.artwork.jobs.poster_metadata import candidates, fill_missing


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
    child = SimpleNamespace(guid=test_user.guid, is_superuser=False, parental_max_age=12)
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
    db_session.add(
        MediaExternalId(media_item_guid=item.guid, provider="tmdb", external_id="123")
    )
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
        "streamarr.infrastructure.cache.control.clear_rendered_layout_cache", AsyncMock()
    )
    request = AsyncMock(return_value={"logo_path": "/new.png"})
    monkeypatch.setattr(job.TMDB, "poster_metadata", request)
    for i in range(2):
        item = MediaItem(title=str(i), media_type=MediaType.MOVIES)
        db_session.add(item)
        await db_session.flush()
        db_session.add(
            MediaExternalId(
                media_item_guid=item.guid, provider="tmdb", external_id=str(i + 1)
            )
        )
    await db_session.commit()
    assert await job.complete_posters(0) == 0
    assert await job.complete_posters(1) == 1
    assert await job.complete_posters(1) == 1
    assert await job.complete_posters(1) == 0
    assert request.await_count == 2
