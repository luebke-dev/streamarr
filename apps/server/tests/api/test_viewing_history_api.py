"""Tests for the Viewing History API endpoints (/api/viewing-history/*)."""

import json
import uuid
from datetime import datetime

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.devices.models.device import Device
from streamarr.modules.media.models.media import MediaItem, MediaType
from streamarr.modules.playback.models.viewing_history import ViewingHistory
from streamarr.modules.users.models.user import User


@pytest.fixture
async def movie(db_session: AsyncSession) -> MediaItem:
    item = MediaItem(title="History Movie", media_type=MediaType.MOVIES)
    db_session.add(item)
    await db_session.commit()
    await db_session.refresh(item)
    return item


@pytest.fixture
async def movie2(db_session: AsyncSession) -> MediaItem:
    item = MediaItem(title="History Movie 2", media_type=MediaType.MOVIES)
    db_session.add(item)
    await db_session.commit()
    await db_session.refresh(item)
    return item


@pytest_asyncio.fixture
async def show_hierarchy(db_session: AsyncSession):
    """Create show -> season -> episode hierarchy."""
    show = MediaItem(title="Test Show", media_type=MediaType.SHOWS)
    db_session.add(show)
    await db_session.flush()

    season = MediaItem(
        title="Season 1",
        media_type=MediaType.SHOWS,
        parent_guid=show.guid,
        sequence_number=1,
    )
    db_session.add(season)
    await db_session.flush()

    ep1 = MediaItem(
        title="Episode 1",
        media_type=MediaType.SHOWS,
        parent_guid=season.guid,
        sequence_number=1,
    )
    ep2 = MediaItem(
        title="Episode 2",
        media_type=MediaType.SHOWS,
        parent_guid=season.guid,
        sequence_number=2,
    )
    db_session.add_all([ep1, ep2])
    await db_session.commit()
    for obj in (show, season, ep1, ep2):
        await db_session.refresh(obj)
    return {"show": show, "season": season, "ep1": ep1, "ep2": ep2}


class TestListViewingHistory:
    async def test_unauthenticated(self, client: AsyncClient):
        resp = await client.get("/api/viewing-history")
        assert resp.status_code == 401

    async def test_empty(self, client: AsyncClient, test_user: User, user_headers):
        resp = await client.get("/api/viewing-history", headers=user_headers)
        assert resp.status_code == 200
        data = resp.json()
        assert data["items"] == []
        assert data["total"] == 0


class TestCreateViewingHistory:
    async def test_create_new(
        self, client: AsyncClient, test_user: User, user_headers, movie
    ):
        resp = await client.post(
            "/api/viewing-history",
            headers=user_headers,
            json={
                "content_type": "movie",
                "movie_guid": str(movie.guid),
                "progress_seconds": 300,
                "duration_seconds": 7200,
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["progress_seconds"] == 300
        assert data["duration_seconds"] == 7200

    async def test_update_existing(
        self, client: AsyncClient, test_user: User, user_headers, movie
    ):
        # Create
        await client.post(
            "/api/viewing-history",
            headers=user_headers,
            json={
                "content_type": "movie",
                "movie_guid": str(movie.guid),
                "progress_seconds": 100,
                "duration_seconds": 7200,
            },
        )

        # Update
        resp = await client.post(
            "/api/viewing-history",
            headers=user_headers,
            json={
                "content_type": "movie",
                "movie_guid": str(movie.guid),
                "progress_seconds": 500,
                "duration_seconds": 7200,
            },
        )
        assert resp.status_code == 200
        assert resp.json()["progress_seconds"] == 500

    async def test_create_without_guid(
        self, client: AsyncClient, test_user: User, user_headers
    ):
        resp = await client.post(
            "/api/viewing-history",
            headers=user_headers,
            json={
                "content_type": "movie",
                "progress_seconds": 100,
            },
        )
        assert resp.status_code == 400

    async def test_create_nonexistent_media(
        self, client: AsyncClient, test_user: User, user_headers
    ):
        resp = await client.post(
            "/api/viewing-history",
            headers=user_headers,
            json={
                "content_type": "movie",
                "movie_guid": str(uuid.uuid4()),
                "progress_seconds": 100,
                "duration_seconds": 7200,
            },
        )
        assert resp.status_code == 404

    async def test_create_with_playlist_context(
        self, client: AsyncClient, test_user: User, user_headers, movie
    ):
        playlist_id = uuid.uuid4()

        resp = await client.post(
            "/api/viewing-history",
            headers=user_headers,
            json={
                "content_type": "movie",
                "movie_guid": str(movie.guid),
                "progress_seconds": 300,
                "duration_seconds": 7200,
                "extra_data": json.dumps(
                    {"playlist_guid": str(playlist_id), "playlist_index": 2}
                ),
            },
        )

        assert resp.status_code == 200
        assert resp.json()["playlist_guid"] == str(playlist_id)
        assert resp.json()["playlist_index"] == 2

        list_resp = await client.get(
            "/api/viewing-history",
            headers=user_headers,
            params={"content_guid": str(movie.guid)},
        )
        assert list_resp.status_code == 200
        history = list_resp.json()["items"][0]
        assert history["playlist_guid"] == str(playlist_id)
        assert history["playlist_index"] == 2


class TestReportPlaystate:
    async def test_reports_history_and_device_status(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        test_user: User,
        user_headers,
        movie,
    ):
        device = Device(
            guid=uuid.uuid4(),
            user_id=test_user.guid,
            device_id="browser-1",
            name="Browser",
            is_active=True,
            is_trusted=False,
        )
        db_session.add(device)
        await db_session.commit()

        resp = await client.post(
            "/api/viewing-history/playstate",
            headers=user_headers,
            json={
                "content_guid": str(movie.guid),
                "progress_seconds": 120,
                "duration_seconds": 3600,
                "is_playing": True,
                "device_guid": str(device.guid),
            },
        )

        assert resp.status_code == 200
        data = resp.json()
        assert data["history"]["progress_seconds"] == 120
        assert data["device_guid"] == str(device.guid)
        assert data["is_playing"] is True

        await db_session.refresh(device)
        assert device.is_playing is True
        assert device.current_media_guid == movie.guid
        assert device.current_playback_position == 120
        assert device.current_playback_duration == 3600

    async def test_playstate_event_semantics_are_persisted(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        test_user: User,
        user_headers,
        movie,
    ):
        start = await client.post(
            "/api/viewing-history/playstate",
            headers=user_headers,
            json={
                "content_guid": str(movie.guid),
                "progress_seconds": 10,
                "duration_seconds": 3600,
                "event_name": "start",
                "is_playing": True,
                "extra_data": json.dumps({"client_session_id": "session-1"}),
            },
        )
        assert start.status_code == 200
        assert start.json()["event_name"] == "start"
        assert start.json()["is_playing"] is True

        pause = await client.post(
            "/api/viewing-history/playstate",
            headers=user_headers,
            json={
                "content_guid": str(movie.guid),
                "progress_seconds": 120,
                "duration_seconds": 3600,
                "event_name": "pause",
                "is_playing": True,
            },
        )
        assert pause.status_code == 200
        assert pause.json()["event_name"] == "pause"
        assert pause.json()["is_playing"] is False
        assert pause.json()["is_paused"] is True

        history = await db_session.get(
            ViewingHistory,
            uuid.UUID(pause.json()["history"]["guid"]),
        )
        extra_data = json.loads(history.extra_data)
        assert extra_data["client_session_id"] == "session-1"
        assert extra_data["playstate"]["last_event"]["event_name"] == "pause"
        assert len(extra_data["playstate"]["events"]) == 2

    async def test_item_playstate_routes_record_payloads(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        test_user: User,
        user_headers,
        movie,
    ):
        device = Device(
            guid=uuid.uuid4(),
            user_id=test_user.guid,
            device_id="external-client",
            name="Living Room",
            is_active=True,
            is_trusted=False,
        )
        db_session.add(device)
        await db_session.commit()

        playing = await client.post(
            f"/api/viewing-history/{movie.guid}/playing",
            headers=user_headers,
            json={
                "position_ticks": 90 * 10_000_000,
                "duration_ticks": 3600 * 10_000_000,
                "play_session_id": "session-1",
                "device_id": "external-client",
                "media_type": "movie",
                "media_title": movie.title,
                "media_source_id": "source-1",
                "audio_stream_index": 1,
                "subtitle_stream_index": 2,
            },
        )

        assert playing.status_code == 200
        data = playing.json()
        assert data["event_name"] == "start"
        assert data["client_session_id"] == "session-1"
        assert data["history"]["progress_seconds"] == 90
        assert data["history"]["duration_seconds"] == 3600
        assert data["history"]["progress_percentage"] == 2.5

        paused = await client.post(
            f"/api/viewing-history/{movie.guid}/progress",
            headers=user_headers,
            json={
                "position_seconds": 120,
                "duration_seconds": 3600,
                "play_session_id": "session-1",
                "device_id": "external-client",
                "is_paused": True,
            },
        )

        assert paused.status_code == 200
        assert paused.json()["event_name"] == "pause"
        assert paused.json()["is_playing"] is False
        assert paused.json()["is_paused"] is True

        await db_session.refresh(device)
        assert device.is_playing is False
        assert device.current_media_guid == movie.guid
        assert device.current_playback_position == 120

        history = await db_session.get(
            ViewingHistory,
            uuid.UUID(paused.json()["history"]["guid"]),
        )
        extra_data = json.loads(history.extra_data)
        assert extra_data["route_source"] == "item_playstate_route"
        assert extra_data["play_session_id"] == "session-1"
        assert extra_data["media_source_id"] == "source-1"
        assert extra_data["audio_stream_index"] == 1
        assert extra_data["subtitle_stream_index"] == 2
        assert extra_data["playstate"]["last_event"]["event_name"] == "pause"

        payload = {
            "position_seconds": 120,
            "duration_seconds": 3600,
            "device_id": "external-client",
        }
        for session_id in ("previous-session", "session-1"):
            result = await client.post(
                f"/api/viewing-history/{movie.guid}/stopped",
                headers=user_headers,
                json={**payload, "play_session_id": session_id},
            )
            assert result.status_code == 200
            assert result.json()["history"]["progress_seconds"] == 120
            await db_session.refresh(device)
            if session_id == "previous-session":
                assert device.current_media_guid == movie.guid
        assert device.current_media_guid is None
        assert device.current_media_title is None
        assert device.current_media_type is None
        assert device.current_playback_position == 0
        assert "playback_clock" not in device.device_info
        assert "playback_ref" not in device.device_info

    async def test_playstate_sessions_surface_latest_client_session(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        test_user: User,
        user_headers,
        movie,
    ):
        start = await client.post(
            "/api/viewing-history/playstate",
            headers=user_headers,
            json={
                "content_guid": str(movie.guid),
                "progress_seconds": 10,
                "duration_seconds": 3600,
                "event_name": "start",
                "is_playing": True,
                "client_session_id": "session-1",
            },
        )
        assert start.status_code == 200
        assert start.json()["client_session_id"] == "session-1"

        pause = await client.post(
            "/api/viewing-history/playstate",
            headers=user_headers,
            json={
                "content_guid": str(movie.guid),
                "progress_seconds": 125,
                "duration_seconds": 3600,
                "event_name": "pause",
                "is_playing": True,
                "client_session_id": "session-1",
            },
        )
        assert pause.status_code == 200

        resp = await client.get(
            "/api/viewing-history/playstate/sessions",
            headers=user_headers,
        )

        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] == 1
        session = data["items"][0]
        assert session["session_id"] == "session-1"
        assert session["content_guid"] == str(movie.guid)
        assert session["media_title"] == movie.title
        assert session["event_name"] == "pause"
        assert session["is_playing"] is False
        assert session["is_paused"] is True
        assert session["progress_seconds"] == 125

    async def test_playstate_sessions_surface_playlist_context(
        self,
        client: AsyncClient,
        test_user: User,
        user_headers,
        movie,
    ):
        playlist_id = uuid.uuid4()

        resp = await client.post(
            "/api/viewing-history/playstate",
            headers=user_headers,
            json={
                "content_guid": str(movie.guid),
                "progress_seconds": 45,
                "duration_seconds": 3600,
                "event_name": "progress",
                "is_playing": True,
                "client_session_id": "playlist-session",
                "playlist_guid": str(playlist_id),
                "playlist_index": 3,
            },
        )
        assert resp.status_code == 200
        assert resp.json()["history"]["playlist_guid"] == str(playlist_id)
        assert resp.json()["history"]["playlist_index"] == 3

        sessions = await client.get(
            "/api/viewing-history/playstate/sessions",
            headers=user_headers,
        )
        assert sessions.status_code == 200
        session = sessions.json()["items"][0]
        assert session["playlist_guid"] == str(playlist_id)
        assert session["playlist_index"] == 3

    async def test_finish_playstate_marks_history_completed(
        self,
        client: AsyncClient,
        test_user: User,
        user_headers,
        movie,
    ):
        resp = await client.post(
            "/api/viewing-history/playstate",
            headers=user_headers,
            json={
                "content_guid": str(movie.guid),
                "progress_seconds": 3600,
                "duration_seconds": 3600,
                "event_name": "finish",
                "is_playing": True,
            },
        )

        assert resp.status_code == 200
        data = resp.json()
        assert data["is_playing"] is False
        assert data["history"]["progress_percentage"] == 100.0
        assert data["history"]["is_completed"] is True

    async def test_rejects_other_users_device(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        test_superuser: User,
        user_headers,
        movie,
    ):
        device = Device(
            guid=uuid.uuid4(),
            user_id=test_superuser.guid,
            device_id="other-device",
            is_active=True,
            is_trusted=False,
        )
        db_session.add(device)
        await db_session.commit()

        resp = await client.post(
            "/api/viewing-history/playstate",
            headers=user_headers,
            json={
                "content_guid": str(movie.guid),
                "progress_seconds": 120,
                "device_guid": str(device.guid),
            },
        )

        assert resp.status_code == 404


class TestDeleteViewingHistory:
    async def test_delete(
        self, client: AsyncClient, test_user: User, user_headers, movie
    ):
        create_resp = await client.post(
            "/api/viewing-history",
            headers=user_headers,
            json={
                "content_type": "movie",
                "movie_guid": str(movie.guid),
                "progress_seconds": 100,
                "duration_seconds": 7200,
            },
        )
        guid = create_resp.json()["guid"]

        resp = await client.delete(f"/api/viewing-history/{guid}", headers=user_headers)
        assert resp.status_code == 204

    async def test_delete_nonexistent(
        self, client: AsyncClient, test_user: User, user_headers
    ):
        resp = await client.delete(
            f"/api/viewing-history/{uuid.uuid4()}", headers=user_headers
        )
        assert resp.status_code == 404


class TestContinueWatching:
    async def test_continue_watching_empty(
        self, client: AsyncClient, test_user: User, user_headers
    ):
        resp = await client.get(
            "/api/viewing-history/continue-watching", headers=user_headers
        )
        assert resp.status_code == 200
        assert resp.json() == []


class TestRecentlyWatched:
    async def test_recently_watched_empty(
        self, client: AsyncClient, test_user: User, user_headers
    ):
        resp = await client.get(
            "/api/viewing-history/recently-watched", headers=user_headers
        )
        assert resp.status_code == 200
        assert resp.json() == []


class TestViewingStats:
    async def test_stats_empty(
        self, client: AsyncClient, test_user: User, user_headers
    ):
        resp = await client.get("/api/viewing-history/stats", headers=user_headers)
        assert resp.status_code == 200
        data = resp.json()
        assert data["total_watched"] == 0
        assert data["total_watch_time_seconds"] == 0


# ===========================================================================
# Extended tests
# ===========================================================================


class TestListViewingHistoryPagination:
    async def test_pagination(
        self, client: AsyncClient, test_user: User, user_headers, movie, movie2
    ):
        # Create two entries
        for m in (movie, movie2):
            await client.post(
                "/api/viewing-history",
                headers=user_headers,
                json={
                    "content_type": "movie",
                    "movie_guid": str(m.guid),
                    "progress_seconds": 100,
                    "duration_seconds": 7200,
                },
            )

        resp = await client.get(
            "/api/viewing-history?per_page=1&page=1", headers=user_headers
        )
        assert resp.status_code == 200
        data = resp.json()
        assert len(data["items"]) == 1
        assert data["total"] == 2
        assert data["total_pages"] == 2

    async def test_filter_by_content_guid(
        self, client: AsyncClient, test_user: User, user_headers, movie, movie2
    ):
        for m in (movie, movie2):
            await client.post(
                "/api/viewing-history",
                headers=user_headers,
                json={
                    "content_type": "movie",
                    "movie_guid": str(m.guid),
                    "progress_seconds": 100,
                    "duration_seconds": 7200,
                },
            )

        resp = await client.get(
            f"/api/viewing-history?content_guid={movie.guid}",
            headers=user_headers,
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] == 1


class TestCreateViewingHistoryExtended:
    async def test_auto_complete_at_90_percent(
        self, client: AsyncClient, test_user: User, user_headers, movie
    ):
        resp = await client.post(
            "/api/viewing-history",
            headers=user_headers,
            json={
                "content_type": "movie",
                "movie_guid": str(movie.guid),
                "progress_seconds": 6600,
                "duration_seconds": 7200,
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["is_completed"] is True
        assert data["progress_percentage"] > 90.0

    async def test_not_completed_below_90(
        self, client: AsyncClient, test_user: User, user_headers, movie
    ):
        resp = await client.post(
            "/api/viewing-history",
            headers=user_headers,
            json={
                "content_type": "movie",
                "movie_guid": str(movie.guid),
                "progress_seconds": 3600,
                "duration_seconds": 7200,
            },
        )
        assert resp.status_code == 200
        assert resp.json()["is_completed"] is False

    async def test_update_resets_completed(
        self, client: AsyncClient, test_user: User, user_headers, movie
    ):
        # Create at 95%
        await client.post(
            "/api/viewing-history",
            headers=user_headers,
            json={
                "content_type": "movie",
                "movie_guid": str(movie.guid),
                "progress_seconds": 6840,
                "duration_seconds": 7200,
            },
        )
        # Update back to 50%
        resp = await client.post(
            "/api/viewing-history",
            headers=user_headers,
            json={
                "content_type": "movie",
                "movie_guid": str(movie.guid),
                "progress_seconds": 3600,
                "duration_seconds": 7200,
            },
        )
        assert resp.status_code == 200
        assert resp.json()["is_completed"] is False

    async def test_episode_guid(
        self, client: AsyncClient, test_user: User, user_headers, show_hierarchy
    ):
        ep = show_hierarchy["ep1"]
        resp = await client.post(
            "/api/viewing-history",
            headers=user_headers,
            json={
                "content_type": "episode",
                "episode_guid": str(ep.guid),
                "progress_seconds": 600,
                "duration_seconds": 2400,
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["episode_guid"] == str(ep.guid)


class TestContinueWatchingExtended:
    async def test_continue_watching_with_items(
        self, client: AsyncClient, test_user: User, user_headers, movie
    ):
        # Create an in-progress entry
        await client.post(
            "/api/viewing-history",
            headers=user_headers,
            json={
                "content_type": "movie",
                "movie_guid": str(movie.guid),
                "progress_seconds": 1800,
                "duration_seconds": 7200,
            },
        )
        resp = await client.get(
            "/api/viewing-history/continue-watching", headers=user_headers
        )
        assert resp.status_code == 200
        items = resp.json()
        assert len(items) == 1
        assert items[0]["movie_guid"] == str(movie.guid)

    async def test_continue_watching_excludes_completed(
        self, client: AsyncClient, test_user: User, user_headers, movie
    ):
        # Create fully watched entry (>90%)
        await client.post(
            "/api/viewing-history",
            headers=user_headers,
            json={
                "content_type": "movie",
                "movie_guid": str(movie.guid),
                "progress_seconds": 7000,
                "duration_seconds": 7200,
            },
        )
        resp = await client.get(
            "/api/viewing-history/continue-watching", headers=user_headers
        )
        assert resp.status_code == 200
        assert resp.json() == []

    async def test_continue_watching_with_limit(
        self, client: AsyncClient, test_user: User, user_headers, movie, movie2
    ):
        for m in (movie, movie2):
            await client.post(
                "/api/viewing-history",
                headers=user_headers,
                json={
                    "content_type": "movie",
                    "movie_guid": str(m.guid),
                    "progress_seconds": 1800,
                    "duration_seconds": 7200,
                },
            )
        resp = await client.get(
            "/api/viewing-history/continue-watching?limit=1", headers=user_headers
        )
        assert resp.status_code == 200
        assert len(resp.json()) == 1

    async def test_continue_watching_content_type_filter(
        self, client: AsyncClient, test_user: User, user_headers, movie, show_hierarchy
    ):
        # Movie progress
        await client.post(
            "/api/viewing-history",
            headers=user_headers,
            json={
                "content_type": "movie",
                "movie_guid": str(movie.guid),
                "progress_seconds": 1800,
                "duration_seconds": 7200,
            },
        )
        # Episode progress
        await client.post(
            "/api/viewing-history",
            headers=user_headers,
            json={
                "content_type": "episode",
                "episode_guid": str(show_hierarchy["ep1"].guid),
                "progress_seconds": 600,
                "duration_seconds": 2400,
            },
        )

        resp = await client.get(
            "/api/viewing-history/continue-watching?content_type=movie",
            headers=user_headers,
        )
        assert resp.status_code == 200
        items = resp.json()
        assert len(items) == 1
        assert items[0]["content_type"] == "movie"


class TestNextUp:
    async def test_next_up_starts_unwatched_show(
        self, client: AsyncClient, test_user: User, user_headers, show_hierarchy
    ):
        resp = await client.get("/api/viewing-history/next-up", headers=user_headers)

        assert resp.status_code == 200
        items = resp.json()
        assert len(items) == 1
        assert items[0]["show_guid"] == str(show_hierarchy["show"].guid)
        assert items[0]["action"] == "start"
        assert items[0]["episode"]["guid"] == str(show_hierarchy["ep1"].guid)

    async def test_next_up_resumes_in_progress_episode(
        self, client: AsyncClient, test_user: User, user_headers, show_hierarchy
    ):
        ep = show_hierarchy["ep1"]
        await client.post(
            "/api/viewing-history",
            headers=user_headers,
            json={
                "content_type": "episode",
                "episode_guid": str(ep.guid),
                "progress_seconds": 600,
                "duration_seconds": 2400,
            },
        )

        resp = await client.get("/api/viewing-history/next-up", headers=user_headers)

        assert resp.status_code == 200
        item = resp.json()[0]
        assert item["action"] == "resume"
        assert item["progress_seconds"] == 600
        assert item["episode"]["guid"] == str(ep.guid)

    @pytest.mark.parametrize("direct", [False, True])
    async def test_next_up_returns_next_after_completed_episode(
        self,
        client: AsyncClient,
        db_session,
        test_user: User,
        user_headers,
        show_hierarchy,
        direct,
    ):
        if direct:
            for key in ("ep1", "ep2"):
                show_hierarchy[key].parent_guid = show_hierarchy["show"].guid
                show_hierarchy[key].media_type = MediaType.EPISODES
            await db_session.commit()
        await client.post(
            "/api/viewing-history",
            headers=user_headers,
            json={
                "content_type": "episode",
                "episode_guid": str(show_hierarchy["ep1"].guid),
                "progress_seconds": 2300,
                "duration_seconds": 2400,
            },
        )

        resp = await client.get("/api/viewing-history/next-up", headers=user_headers)

        assert resp.status_code == 200
        item = resp.json()[0]
        assert item["action"] == "next"
        assert item["episode"]["guid"] == str(show_hierarchy["ep2"].guid)

        for suffix in ("", "?content_type=episode"):
            resume = await client.get(
                f"/api/viewing-history/continue-watching{suffix}", headers=user_headers
            )
            assert resume.status_code == 200
            (card,) = resume.json()
            assert (
                card["episode_guid"]
                == card["media_item"]["guid"]
                == item["episode"]["guid"]
            )
            assert card["show_guid"] == str(show_hierarchy["show"].guid)
            assert card["season_number"] == (None if direct else 1)
            assert card["episode_number"] == 2
            assert card["progress_percentage"] == card["progress_seconds"] == 0
            assert card["duration_seconds"] is None
            assert card["playlist_guid"] is None

        from streamarr.modules.media.models.media import MediaFile

        url = "/api/viewing-history/continue-watching?available_only=true"
        db_session.add(
            MediaFile(
                media_item_guid=show_hierarchy["ep1"].guid, file_path="/test/first"
            )
        )
        await db_session.commit()
        assert (await client.get(url, headers=user_headers)).json() == []
        db_session.add(
            MediaFile(
                media_item_guid=show_hierarchy["ep2"].guid, file_path="/test/next"
            )
        )
        await db_session.commit()
        (card,) = (await client.get(url, headers=user_headers)).json()
        assert card["episode_guid"] == str(show_hierarchy["ep2"].guid)

        history = await client.get("/api/viewing-history", headers=user_headers)
        assert history.json()["total"] == 1
        assert history.json()["items"][0]["episode_guid"] == str(
            show_hierarchy["ep1"].guid
        )

    async def test_continue_crosses_season_and_keeps_real_position(
        self,
        client,
        db_session,
        test_user,
        test_user2,
        user_headers,
        show_hierarchy,
        movie,
    ):
        from datetime import datetime, timedelta

        season = MediaItem(
            title="Season 2",
            media_type=MediaType.SEASONS,
            parent_guid=show_hierarchy["show"].guid,
            sequence_number=2,
        )
        db_session.add(season)
        await db_session.flush()
        episode = MediaItem(
            title="Return",
            media_type=MediaType.EPISODES,
            parent_guid=season.guid,
            sequence_number=1,
        )
        db_session.add(episode)
        await db_session.flush()
        now = datetime.now()
        db_session.add_all(
            [
                ViewingHistory(
                    user_guid=test_user.guid,
                    media_item_guid=movie.guid,
                    progress_seconds=60,
                    progress_percentage=10,
                    last_watched_at=now - timedelta(hours=1),
                ),
                ViewingHistory(
                    user_guid=test_user.guid,
                    media_item_guid=show_hierarchy["ep2"].guid,
                    is_completed=True,
                    last_watched_at=now,
                ),
                ViewingHistory(
                    user_guid=test_user2.guid,
                    media_item_guid=episode.guid,
                    is_completed=True,
                    last_watched_at=now,
                ),
            ]
        )
        await db_session.commit()
        endpoint = "/api/viewing-history/continue-watching"
        result = await client.get(endpoint + "?limit=1", headers=user_headers)
        (card,) = result.json()
        assert (card["season_number"], card["episode_number"]) == (2, 1)
        assert card["episode_guid"] == str(episode.guid)
        assert card["progress_seconds"] == 0
        movies = await client.get(
            endpoint + "?content_type=movie", headers=user_headers
        )
        assert [x["movie_guid"] for x in movies.json()] == [str(movie.guid)]

        await client.post(
            "/api/viewing-history",
            headers=user_headers,
            json={
                "content_type": "episode",
                "episode_guid": str(episode.guid),
                "progress_seconds": 30,
                "duration_seconds": 2400,
            },
        )
        result = await client.get(
            endpoint + "?content_type=episode", headers=user_headers
        )
        (card,) = result.json()
        assert card["episode_guid"] == str(episode.guid)
        assert card["progress_seconds"] == 30

    async def test_next_up_replays_finished_show(
        self, client: AsyncClient, test_user: User, user_headers, show_hierarchy
    ):
        for ep_key in ("ep1", "ep2"):
            await client.post(
                "/api/viewing-history",
                headers=user_headers,
                json={
                    "content_type": "episode",
                    "episode_guid": str(show_hierarchy[ep_key].guid),
                    "progress_seconds": 2300,
                    "duration_seconds": 2400,
                },
            )

        resp = await client.get("/api/viewing-history/next-up", headers=user_headers)

        assert resp.status_code == 200
        item = resp.json()[0]
        assert item["action"] == "replay"
        assert item["episode"]["guid"] == str(show_hierarchy["ep1"].guid)
        resume = await client.get(
            "/api/viewing-history/continue-watching", headers=user_headers
        )
        assert resume.status_code == 200 and resume.json() == []

    async def test_next_up_show_filter_not_found(
        self, client: AsyncClient, test_user: User, user_headers
    ):
        resp = await client.get(
            f"/api/viewing-history/next-up?show_guid={uuid.uuid4()}",
            headers=user_headers,
        )

        assert resp.status_code == 404

    async def test_next_up_can_exclude_unwatched(
        self, client: AsyncClient, test_user: User, user_headers, show_hierarchy
    ):
        resp = await client.get(
            "/api/viewing-history/next-up?include_unwatched=false",
            headers=user_headers,
        )

        assert resp.status_code == 200
        assert resp.json() == []


class TestRecentlyWatchedExtended:
    async def test_recently_watched_with_items(
        self, client: AsyncClient, test_user: User, user_headers, movie
    ):
        await client.post(
            "/api/viewing-history",
            headers=user_headers,
            json={
                "content_type": "movie",
                "movie_guid": str(movie.guid),
                "progress_seconds": 7000,
                "duration_seconds": 7200,
            },
        )
        resp = await client.get(
            "/api/viewing-history/recently-watched", headers=user_headers
        )
        assert resp.status_code == 200
        items = resp.json()
        assert len(items) == 1
        assert items[0]["is_completed"] is True

    async def test_recently_watched_includes_completed(
        self, client: AsyncClient, test_user: User, user_headers, movie, movie2
    ):
        # One completed, one in-progress
        await client.post(
            "/api/viewing-history",
            headers=user_headers,
            json={
                "content_type": "movie",
                "movie_guid": str(movie.guid),
                "progress_seconds": 7000,
                "duration_seconds": 7200,
            },
        )
        await client.post(
            "/api/viewing-history",
            headers=user_headers,
            json={
                "content_type": "movie",
                "movie_guid": str(movie2.guid),
                "progress_seconds": 1000,
                "duration_seconds": 7200,
            },
        )
        resp = await client.get(
            "/api/viewing-history/recently-watched", headers=user_headers
        )
        assert resp.status_code == 200
        assert len(resp.json()) == 2

    async def test_recently_watched_with_limit(
        self, client: AsyncClient, test_user: User, user_headers, movie, movie2
    ):
        for m in (movie, movie2):
            await client.post(
                "/api/viewing-history",
                headers=user_headers,
                json={
                    "content_type": "movie",
                    "movie_guid": str(m.guid),
                    "progress_seconds": 1000,
                    "duration_seconds": 7200,
                },
            )
        resp = await client.get(
            "/api/viewing-history/recently-watched?limit=1", headers=user_headers
        )
        assert resp.status_code == 200
        assert len(resp.json()) == 1

    async def test_recently_watched_episode_hierarchy(
        self, client: AsyncClient, test_user: User, user_headers, show_hierarchy
    ):
        ep = show_hierarchy["ep1"]
        await client.post(
            "/api/viewing-history",
            headers=user_headers,
            json={
                "content_type": "episode",
                "episode_guid": str(ep.guid),
                "progress_seconds": 600,
                "duration_seconds": 2400,
            },
        )
        resp = await client.get(
            "/api/viewing-history/recently-watched", headers=user_headers
        )
        assert resp.status_code == 200
        items = resp.json()
        assert len(items) == 1
        assert items[0]["content_type"] == "episode"
        assert items[0]["episode_guid"] == str(ep.guid)


class TestViewingStatsExtended:
    async def test_stats_with_movies(
        self, client: AsyncClient, test_user: User, user_headers, movie, movie2
    ):
        # One completed movie, one in-progress
        await client.post(
            "/api/viewing-history",
            headers=user_headers,
            json={
                "content_type": "movie",
                "movie_guid": str(movie.guid),
                "progress_seconds": 7000,
                "duration_seconds": 7200,
            },
        )
        await client.post(
            "/api/viewing-history",
            headers=user_headers,
            json={
                "content_type": "movie",
                "movie_guid": str(movie2.guid),
                "progress_seconds": 1800,
                "duration_seconds": 7200,
            },
        )

        resp = await client.get("/api/viewing-history/stats", headers=user_headers)
        assert resp.status_code == 200
        data = resp.json()
        assert data["total_watched"] == 2
        assert data["total_movies_watched"] == 1  # Only completed
        assert data["completed_content"] == 1
        assert data["in_progress_content"] == 1
        assert data["total_watch_time_seconds"] == 8800

    @pytest.mark.parametrize("typed", [False, True], ids=["legacy", "typed"])
    async def test_stats_with_episodes(
        self,
        client: AsyncClient,
        test_user: User,
        user_headers,
        show_hierarchy,
        db_session: AsyncSession,
        typed: bool,
    ):
        if typed:
            show_hierarchy["season"].media_type = MediaType.SEASONS
            for key in ("ep1", "ep2"):
                show_hierarchy[key].media_type = MediaType.EPISODES

        # A completed season must not inflate the episode count.
        db_session.add(
            ViewingHistory(
                user_guid=test_user.guid,
                media_item_guid=show_hierarchy["season"].guid,
                is_completed=True,
            )
        )
        await db_session.commit()

        for ep_key in ("ep1", "ep2"):
            ep = show_hierarchy[ep_key]
            await client.post(
                "/api/viewing-history",
                headers=user_headers,
                json={
                    "content_type": "episode",
                    "episode_guid": str(ep.guid),
                    "progress_seconds": 2300,
                    "duration_seconds": 2400,
                },
            )
        resp = await client.get("/api/viewing-history/stats", headers=user_headers)
        assert resp.status_code == 200
        data = resp.json()
        assert data["total_episodes_watched"] == 2
        assert data["total_watch_time_hours"] > 0


class TestDeleteViewingHistoryExtended:
    async def test_delete_other_users_history(
        self,
        client: AsyncClient,
        test_user: User,
        test_superuser: User,
        user_headers,
        admin_headers,
        movie,
    ):
        """Regular user cannot delete another user's history (filtered by user_guid)."""
        # Create history as admin
        create_resp = await client.post(
            "/api/viewing-history",
            headers=admin_headers,
            json={
                "content_type": "movie",
                "movie_guid": str(movie.guid),
                "progress_seconds": 100,
                "duration_seconds": 7200,
            },
        )
        guid = create_resp.json()["guid"]

        # Try to delete as regular user -> should be 404 (not found for this user)
        resp = await client.delete(f"/api/viewing-history/{guid}", headers=user_headers)
        assert resp.status_code == 404


# ===========================================================================
# Additional coverage tests - content_type filter, continue watching, etc.
# ===========================================================================


class TestListViewingHistoryContentTypeFilter:
    async def test_history_filters_and_totals_apply_before_pagination(
        self, client: AsyncClient, user_headers, movie, show_hierarchy
    ):
        for field, guid, seconds in [
            ("movie", movie.guid, 100),
            ("episode", show_hierarchy["ep1"].guid, 100),
            ("episode", show_hierarchy["ep2"].guid, 20),
        ]:
            response = await client.post(
                "/api/viewing-history",
                headers=user_headers,
                json={
                    "content_type": field,
                    f"{field}_guid": str(guid),
                    "progress_seconds": seconds,
                    "duration_seconds": 100,
                },
            )
            assert response.status_code == 200

        async def page(**filters):
            result = await client.get(
                "/api/viewing-history",
                headers=user_headers,
                params={"per_page": 1, **filters},
            )
            assert result.status_code == 200, result.text
            return result.json()

        for status, name in (("completed", "ep1"), ("in_progress", "ep2")):
            data = await page(content_type="episode", status=status)
            assert data["total_pages"] == data["total"] == 1
            assert data["items"][0]["episode_guid"] == str(show_hierarchy[name].guid)
        assert (await page(content_type="movie"))["items"][0]["movie_guid"] == str(
            movie.guid
        )
        assert (await page(content_type="music"))["total"] == 0
        assert (await page(content_type="movie", status="in_progress"))["total"] == 0
        a = await page(status="completed")
        b = await page(status="completed", page=2)
        assert a["total_pages"] == b["total"] == 2
        assert a["items"][0]["guid"] != b["items"][0]["guid"]

    async def test_filter_by_content_type_param(
        self, client: AsyncClient, test_user: User, user_headers, movie
    ):
        """GET /viewing-history with content_type filter param."""
        # Create a history entry
        await client.post(
            "/api/viewing-history",
            headers=user_headers,
            json={
                "content_type": "movie",
                "movie_guid": str(movie.guid),
                "progress_seconds": 100,
                "duration_seconds": 7200,
            },
        )

        # The endpoint accepts content_type as a query param but it's not used
        # for filtering in the query (only content_guid is). The param still parses.
        resp = await client.get(
            "/api/viewing-history?content_type=movie",
            headers=user_headers,
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] >= 1


class TestContinueWatchingEpisodeDedup:
    async def test_continue_watching_episode_dedup(
        self, client: AsyncClient, test_user: User, user_headers, show_hierarchy
    ):
        """Continue watching deduplicates episodes from the same show."""
        # Watch two episodes from the same show
        for ep_key in ("ep1", "ep2"):
            ep = show_hierarchy[ep_key]
            await client.post(
                "/api/viewing-history",
                headers=user_headers,
                json={
                    "content_type": "episode",
                    "episode_guid": str(ep.guid),
                    "progress_seconds": 600,
                    "duration_seconds": 2400,
                },
            )

        resp = await client.get(
            "/api/viewing-history/continue-watching",
            headers=user_headers,
        )
        assert resp.status_code == 200
        items = resp.json()
        # Should be deduplicated to 1 entry per show
        assert len(items) == 1
        assert items[0]["content_type"] == "episode"
        assert items[0]["show_title"] == "Test Show"
        assert items[0]["season_number"] == 1

    @pytest.mark.parametrize("episode_type", [MediaType.SHOWS, MediaType.EPISODES])
    async def test_continue_watching_episode_filter(
        self,
        client: AsyncClient,
        test_user: User,
        user_headers,
        movie,
        show_hierarchy,
        db_session,
        episode_type,
    ):
        """Both legacy show children and typed episodes belong in the picker."""
        show_hierarchy["ep1"].media_type = episode_type
        await db_session.commit()
        # Movie progress
        await client.post(
            "/api/viewing-history",
            headers=user_headers,
            json={
                "content_type": "movie",
                "movie_guid": str(movie.guid),
                "progress_seconds": 1800,
                "duration_seconds": 7200,
            },
        )
        # Episode progress
        ep = show_hierarchy["ep1"]
        await client.post(
            "/api/viewing-history",
            headers=user_headers,
            json={
                "content_type": "episode",
                "episode_guid": str(ep.guid),
                "progress_seconds": 600,
                "duration_seconds": 2400,
            },
        )

        resp = await client.get(
            "/api/viewing-history/continue-watching?content_type=episode",
            headers=user_headers,
        )
        assert resp.status_code == 200
        items = resp.json()
        assert len(items) == 1
        assert items[0]["content_type"] == "episode"


class TestRecentlyWatchedEpisodeHierarchy:
    async def test_recently_watched_show_hierarchy(
        self, client: AsyncClient, test_user: User, user_headers, show_hierarchy
    ):
        """Recently watched includes show_title, season_number, episode_number."""
        ep = show_hierarchy["ep1"]
        await client.post(
            "/api/viewing-history",
            headers=user_headers,
            json={
                "content_type": "episode",
                "episode_guid": str(ep.guid),
                "progress_seconds": 2300,
                "duration_seconds": 2400,
            },
        )
        resp = await client.get(
            "/api/viewing-history/recently-watched", headers=user_headers
        )
        assert resp.status_code == 200
        items = resp.json()
        assert len(items) == 1
        assert items[0]["show_title"] == "Test Show"
        assert items[0]["season_number"] == 1
        assert items[0]["episode_number"] == 1

    async def test_recently_watched_completed_items(
        self, client: AsyncClient, test_user: User, user_headers, movie
    ):
        """Recently watched includes completed items."""
        # Create a completed entry (>90%)
        await client.post(
            "/api/viewing-history",
            headers=user_headers,
            json={
                "content_type": "movie",
                "movie_guid": str(movie.guid),
                "progress_seconds": 7000,
                "duration_seconds": 7200,
            },
        )
        resp = await client.get(
            "/api/viewing-history/recently-watched", headers=user_headers
        )
        assert resp.status_code == 200
        items = resp.json()
        assert len(items) == 1
        assert items[0]["is_completed"] is True


class TestCreateViewingHistorySong:
    async def test_create_song_history(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        test_user: User,
        user_headers,
    ):
        """Create viewing history for a song."""
        song = MediaItem(title="Test Song", media_type=MediaType.SONGS)
        db_session.add(song)
        await db_session.commit()
        await db_session.refresh(song)

        resp = await client.post(
            "/api/viewing-history",
            headers=user_headers,
            json={
                "content_type": "music",
                "song_guid": str(song.guid),
                "progress_seconds": 60,
                "duration_seconds": 240,
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["song_guid"] == str(song.guid)


# ===========================================================================
# Additional coverage tests
# ===========================================================================


class TestCreateViewingHistoryNoDuration:
    async def test_create_with_zero_duration(
        self, client: AsyncClient, test_user: User, user_headers, movie
    ):
        """Create history with duration_seconds=0."""
        resp = await client.post(
            "/api/viewing-history",
            headers=user_headers,
            json={
                "content_type": "movie",
                "movie_guid": str(movie.guid),
                "progress_seconds": 100,
                "duration_seconds": 0,
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["is_completed"] is False
        assert data["progress_percentage"] == 0.0

    async def test_update_without_duration(
        self, client: AsyncClient, test_user: User, user_headers, movie
    ):
        """Update existing entry without providing duration_seconds."""
        # Create first
        await client.post(
            "/api/viewing-history",
            headers=user_headers,
            json={
                "content_type": "movie",
                "movie_guid": str(movie.guid),
                "progress_seconds": 100,
                "duration_seconds": 7200,
            },
        )
        # Update without duration
        resp = await client.post(
            "/api/viewing-history",
            headers=user_headers,
            json={
                "content_type": "movie",
                "movie_guid": str(movie.guid),
                "progress_seconds": 200,
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        # duration_seconds should remain from original
        assert data["duration_seconds"] == 7200


class TestContinueWatchingGameFilter:
    async def test_continue_watching_game_filter(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        test_user: User,
        user_headers,
    ):
        """Test content_type=game filter for continue watching."""
        game = MediaItem(title="Test Game", media_type=MediaType.GAMES)
        db_session.add(game)
        await db_session.commit()
        await db_session.refresh(game)

        await client.post(
            "/api/viewing-history",
            headers=user_headers,
            json={
                "content_type": "game",
                "movie_guid": str(game.guid),
                "progress_seconds": 100,
                "duration_seconds": 600,
            },
        )

        resp = await client.get(
            "/api/viewing-history/continue-watching?content_type=game",
            headers=user_headers,
        )
        assert resp.status_code == 200

    async def test_continue_watching_music_filter(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        test_user: User,
        user_headers,
    ):
        """Only the resume row groups tracks. The history still has both songs."""
        artist = MediaItem(title="Artist", media_type=MediaType.ARTISTS)
        album = MediaItem(
            title="Album",
            media_type=MediaType.ALBUMS,
            parent=artist,
            poster_path="/album.jpg",
            release_date=datetime(1993, 11, 9, 12, 30),
        )
        songs = [
            MediaItem(title=title, media_type=MediaType.SONGS, parent=album)
            for title in ("First", "Second")
        ]
        db_session.add_all(songs)
        await db_session.commit()
        for index, song in enumerate(songs):
            response = await client.post(
                "/api/viewing-history",
                headers=user_headers,
                json={
                    "content_type": "music",
                    "song_guid": str(song.guid),
                    "progress_seconds": 30 + index * 55,
                    "duration_seconds": 240,
                },
            )
            assert response.status_code == 200
        # SQLite defaults to one-second resolution. Make the order deterministic.
        from sqlalchemy import update

        await db_session.execute(
            update(ViewingHistory)
            .where(ViewingHistory.media_item_guid == songs[0].guid)
            .values(last_watched_at=datetime(2020, 1, 1))
        )
        await db_session.commit()

        for query in ("", "?content_type=music", "?content_type=songs"):
            resp = await client.get(
                f"/api/viewing-history/continue-watching{query}", headers=user_headers
            )
            assert resp.status_code == 200
            (card,) = resp.json()
            assert card["music_context"]["guid"] == str(album.guid)
            assert card["music_context"]["title"] == "Album"
            assert card["music_context"]["media_type"] == "ALBUMS"
            assert card["music_context"]["poster_path"] == "/album.jpg"
            assert card["music_context"]["release_date"] == "1993-11-09"
            assert card["song_guid"] == card["media_item"]["guid"] == str(songs[1].guid)
            assert card["movie_guid"] is None
            assert card["progress_seconds"] == 85
        history = await client.get(
            "/api/viewing-history?content_type=music", headers=user_headers
        )
        assert {card["media_item"]["guid"] for card in history.json()["items"]} == {
            str(song.guid) for song in songs
        }

    async def test_music_groups_before_limit_and_uses_artist_without_album(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        test_user: User,
        user_headers,
    ):
        artist = MediaItem(title="Artist", media_type=MediaType.ARTISTS)
        first = MediaItem(
            title="Self titled", media_type=MediaType.ALBUMS, parent=artist
        )
        second = MediaItem(
            title="Self titled", media_type=MediaType.ALBUMS, parent=artist
        )
        missing = MediaItem(
            title="Unknown Album", media_type=MediaType.ALBUMS, parent=artist
        )
        parents = [None, first, second, second, artist, missing, second]
        songs = [
            MediaItem(title=f"Track {n}", media_type=MediaType.SONGS, parent=parent)
            for n, parent in enumerate(parents)
        ]
        for n, song in enumerate(songs):
            db_session.add(
                ViewingHistory(
                    user_guid=test_user.guid,
                    media_item=song,
                    progress_seconds=n + 1,
                    progress_percentage=25,
                    last_watched_at=datetime(2025, 1, n + 1),
                    is_completed=n == 6,
                )
            )
        await db_session.commit()
        resp = await client.get(
            "/api/viewing-history/continue-watching?limit=3",
            headers=user_headers,
        )
        assert resp.status_code == 200
        assert [row["song_guid"] for row in resp.json()] == [
            str(songs[n].guid) for n in (5, 3, 1)
        ]
        assert [row["music_context"]["guid"] for row in resp.json()] == [
            str(parent.guid) for parent in (artist, second, first)
        ]
        assert resp.json()[0]["music_context"]["media_type"] == "ARTISTS"

        test_user.parental_max_age = 12
        artist.min_age = 18
        await db_session.commit()
        for query in ("", "?content_type=music"):
            result = await client.get(
                f"/api/viewing-history/continue-watching{query}", headers=user_headers
            )
            (orphan,) = result.json()
            assert orphan["music_context"] is None
            assert orphan["song_guid"] == str(songs[0].guid)

    async def test_continue_watching_book_filter(
        self, client: AsyncClient, test_user: User, user_headers
    ):
        """Test content_type=book filter (even if no items)."""
        resp = await client.get(
            "/api/viewing-history/continue-watching?content_type=book",
            headers=user_headers,
        )
        assert resp.status_code == 200
        assert resp.json() == []


class TestListViewingHistoryShowType:
    async def test_list_with_show_type_item(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        test_user: User,
        user_headers,
    ):
        """List viewing history with a SHOWS item that has no parent (show-level)."""
        show = MediaItem(title="Show Level Item", media_type=MediaType.SHOWS)
        db_session.add(show)
        await db_session.commit()
        await db_session.refresh(show)

        await client.post(
            "/api/viewing-history",
            headers=user_headers,
            json={
                "content_type": "show",
                "movie_guid": str(show.guid),
                "progress_seconds": 100,
                "duration_seconds": 3600,
            },
        )

        resp = await client.get("/api/viewing-history", headers=user_headers)
        assert resp.status_code == 200
        items = resp.json()["items"]
        # Find our show item
        show_items = [i for i in items if i.get("movie_guid") == str(show.guid)]
        assert len(show_items) >= 1


class TestViewingHistoryAccessPolicy:
    """Contract tests: the central media-access policy gates history writes."""

    async def test_create_respects_library_permissions(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        test_user: User,
        user_headers,
        movie,
    ):
        test_user.allowed_libraries = []
        await db_session.commit()

        resp = await client.post(
            "/api/viewing-history",
            headers=user_headers,
            json={
                "content_type": "movie",
                "movie_guid": str(movie.guid),
                "progress_seconds": 100,
                "duration_seconds": 7200,
            },
        )
        assert resp.status_code == 403

    async def test_create_respects_parental_controls(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        test_user: User,
        user_headers,
    ):
        test_user.parental_max_age = 12
        item = MediaItem(title="Adult Movie", media_type=MediaType.MOVIES, min_age=18)
        db_session.add(item)
        await db_session.commit()
        await db_session.refresh(item)

        resp = await client.post(
            "/api/viewing-history",
            headers=user_headers,
            json={
                "content_type": "movie",
                "movie_guid": str(item.guid),
                "progress_seconds": 100,
                "duration_seconds": 7200,
            },
        )
        # min_age denials are masked as 404 by the central read policy
        assert resp.status_code == 404

    async def test_playstate_respects_library_permissions(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        test_user: User,
        user_headers,
        movie,
    ):
        test_user.allowed_libraries = []
        await db_session.commit()

        resp = await client.post(
            "/api/viewing-history/playstate",
            headers=user_headers,
            json={"content_guid": str(movie.guid), "progress_seconds": 100},
        )
        assert resp.status_code == 403


async def test_next_up_queries_are_bounded_and_progress_is_user_scoped(
    db_session, test_user, test_user2
):
    from sqlalchemy import event

    from streamarr.modules.playback.services.viewing_history import (
        ViewingHistoryService,
    )
    from streamarr.modules.users.services.permission import PermissionService

    permissions = await PermissionService(db_session).resolve_user_permissions(
        test_user.guid
    )
    for index in range(20):
        show = MediaItem(
            guid=uuid.uuid4(), title=f"Series {index:02}", media_type=MediaType.SHOWS
        )
        season = MediaItem(
            guid=uuid.uuid4(),
            parent_guid=show.guid,
            title="Staffel 2",
            media_type=MediaType.SEASONS if index % 2 else MediaType.SHOWS,
        )
        episode = MediaItem(
            guid=uuid.uuid4(),
            parent_guid=season.guid,
            title="Pilot",
            sequence_number=1,
            media_type=MediaType.EPISODES if index % 2 else MediaType.SHOWS,
        )
        db_session.add_all([show, season, episode])
        db_session.add(
            ViewingHistory(
                user_guid=test_user2.guid,
                media_item_guid=episode.guid,
                progress_percentage=50,
                progress_seconds=60,
            )
        )
    await db_session.flush()
    service = ViewingHistoryService(db_session)
    connection = (await db_session.connection()).sync_connection
    queries = []

    def count(_conn, _cursor, statement, _params, _context, _many):
        queries.append(statement)

    event.listen(connection, "before_cursor_execute", count)
    try:
        shows = await service.list_top_level_shows(test_user, permissions)
        choices = await service.next_up_for_shows(
            test_user, permissions, shows, include_unwatched=True
        )
        assert len(choices) == 20
        assert all(choice[2:] == (2, "start", 0) for choice in choices)
        assert len(queries) == 3
        queries.clear()
        sessions = await service.list_recent_sessions(test_user2.guid, 20)
        assert [row.media_item.title for row in sessions] == ["Pilot"] * 20
        assert len(queries) == 1
    finally:
        event.remove(connection, "before_cursor_execute", count)


@pytest.mark.parametrize("blocked", ["library", "show", "season", "episodes"])
async def test_next_up_respects_access_at_every_level(
    blocked, client, db_session, test_user, user_headers, show_hierarchy
):
    test_user.parental_max_age = 12
    db_session.add(
        ViewingHistory(
            user_guid=test_user.guid,
            media_item_guid=show_hierarchy["ep1"].guid,
            is_completed=True,
        )
    )
    if blocked == "library":
        test_user.allowed_libraries = []
    elif blocked == "episodes":
        show_hierarchy["ep1"].min_age = show_hierarchy["ep2"].min_age = 18
    else:
        show_hierarchy[blocked].min_age = 18
    await db_session.commit()
    response = await client.get("/api/viewing-history/next-up", headers=user_headers)
    assert response.status_code == 200 and response.json() == []
    resume = await client.get(
        "/api/viewing-history/continue-watching", headers=user_headers
    )
    assert resume.status_code == 200 and resume.json() == []
