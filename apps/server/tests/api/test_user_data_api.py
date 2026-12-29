"""Tests for media user-data endpoints (/api/media/{item}/user-data)."""

import json
import uuid
from datetime import UTC, datetime

from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.automation.jobs.descriptions import now, source_key
from streamarr.modules.automation.models.assistant import DescriptionJob
from streamarr.modules.media.models.media import (
    AvailabilityStatus,
    MediaItem,
    MediaType,
)
from streamarr.modules.metadata.models.media_translation import MediaItemTranslation
from streamarr.modules.playback.models.viewing_history import ViewingHistory
from streamarr.modules.users.models.user import User


async def _create_media_item(db: AsyncSession, **overrides) -> MediaItem:
    defaults = {
        "guid": uuid.uuid4(),
        "title": "User Data Movie",
        "media_type": MediaType.MOVIES,
        "availability_status": AvailabilityStatus.UNKNOWN,
        "created_at": datetime.now(UTC),
        "updated_at": datetime.now(UTC),
    }
    defaults.update(overrides)
    item = MediaItem(**defaults)
    db.add(item)
    await db.commit()
    await db.refresh(item)
    return item


class TestMediaUserData:
    async def test_get_requires_auth(self, client: AsyncClient):
        resp = await client.get(f"/api/media/{uuid.uuid4()}/user-data")
        assert resp.status_code == 401

    async def test_get_empty_user_data(
        self, client: AsyncClient, db_session: AsyncSession, test_user: User, user_headers
    ):
        item = await _create_media_item(db_session)

        resp = await client.get(f"/api/media/{item.guid}/user-data", headers=user_headers)

        assert resp.status_code == 200
        data = resp.json()
        assert data["media_item_guid"] == str(item.guid)
        assert "description" not in data
        assert data["is_favorite"] is False
        assert "is_liked" not in data and "liked_at" not in data
        assert data["is_recommendation_hidden"] is False
        assert data["is_played"] is False
        assert data["playback_position_seconds"] == 0
        assert data["progress_percentage"] == 0.0

    async def test_poster_description_matches_detail_across_metadata_changes(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        test_user: User,
        user_headers,
    ):
        test_user.ui_language = "de-DE"
        item = await _create_media_item(db_session, description="Original")
        url = f"/api/media/{item.guid}"

        async def check_description(expected):
            preview = await client.get(
                url + "/user-data",
                params={"include_description": True},
                headers=user_headers,
            )
            detail = await client.get(url, headers=user_headers)
            assert preview.status_code == detail.status_code == 200
            assert (
                preview.json()["description"]
                == detail.json()["description"]
                == expected
            )
            assert preview.json()["is_favorite"] is False

        await check_description("Original")
        db_session.add(
            DescriptionJob(
                item_guid=item.guid,
                language="de",
                source_revision=source_key(item.description, {}, "de"),
                due_at=now(),
                model="fake",
                prompt_revision="fake",
                state="complete",
                description="Übersetzt",
            )
        )
        await db_session.commit()
        await check_description("Übersetzt")
        item.description = "Revised source"
        await db_session.commit()
        await check_description("Revised source")
        db_session.add(
            MediaItemTranslation(
                media_item_guid=item.guid, language="de", description="Eigene Fassung"
            )
        )
        await db_session.commit()
        await check_description("Eigene Fassung")

    async def test_update_favorite_and_playstate(
        self, client: AsyncClient, db_session: AsyncSession, test_user: User, user_headers
    ):
        item = await _create_media_item(db_session)

        resp = await client.put(
            f"/api/media/{item.guid}/user-data",
            headers=user_headers,
            json={
                "is_favorite": True,
                "playback_position_seconds": 90,
                "duration_seconds": 100,
            },
        )

        assert resp.status_code == 200
        data = resp.json()
        assert data["is_favorite"] is True
        assert data["playback_position_seconds"] == 90
        assert data["duration_seconds"] == 100
        assert data["progress_percentage"] == 90.0

        played = await client.put(
            f"/api/media/{item.guid}/user-data",
            headers=user_headers,
            json={"is_played": True},
        )
        assert played.status_code == 200
        assert played.json()["is_played"] is True
        assert played.json()["progress_percentage"] == 100.0

    async def test_media_likes_are_not_an_api_option(
        self, client: AsyncClient, db_session: AsyncSession, user_headers
    ):
        item = await _create_media_item(db_session)
        root = f"/api/media/{item.guid}"
        for method in (client.post, client.delete):
            assert (await method(root + "/like", headers=user_headers)).status_code in (404, 405)
        response = await client.put(
            root + "/user-data", headers=user_headers, json={"is_liked": True, "is_favorite": True}
        )
        assert response.status_code == 422
        result = await client.get(root + "/user-data", headers=user_headers)
        assert not result.json()["is_favorite"]

    async def test_update_selected_track_preferences(
        self, client: AsyncClient, db_session: AsyncSession, test_user: User, user_headers
    ):
        item = await _create_media_item(db_session)

        resp = await client.put(
            f"/api/media/{item.guid}/user-data",
            headers=user_headers,
            json={
                "selected_audio_track_index": 1,
                "selected_subtitle_track_index": 2,
                "selected_subtitle_track_id": "opensubtitles:sub-en",
                "selected_audio_language": "de",
                "selected_subtitle_language": "en",
            },
        )

        assert resp.status_code == 200
        data = resp.json()
        assert data["selected_audio_track_index"] == 1
        assert data["selected_subtitle_track_index"] == 2
        assert data["selected_subtitle_track_id"] == "opensubtitles:sub-en"
        assert data["selected_audio_language"] == "de"
        assert data["selected_subtitle_language"] == "en"

        history_result = await db_session.execute(
            select(ViewingHistory).where(
                ViewingHistory.user_guid == test_user.guid,
                ViewingHistory.media_item_guid == item.guid,
            )
        )
        history = history_result.scalar_one()
        extra_data = json.loads(history.extra_data)
        assert extra_data["playback_preferences"]["audio_track_index"] == 1

    async def test_clear_selected_track_preferences_preserves_progress(
        self, client: AsyncClient, db_session: AsyncSession, test_user: User, user_headers
    ):
        item = await _create_media_item(db_session)
        await client.put(
            f"/api/media/{item.guid}/user-data",
            headers=user_headers,
            json={
                "playback_position_seconds": 50,
                "duration_seconds": 100,
                "selected_audio_track_index": 1,
                "selected_subtitle_track_id": "sub-en",
            },
        )

        resp = await client.put(
            f"/api/media/{item.guid}/user-data",
            headers=user_headers,
            json={
                "selected_audio_track_index": None,
                "selected_subtitle_track_id": None,
            },
        )

        assert resp.status_code == 200
        data = resp.json()
        assert data["playback_position_seconds"] == 50
        assert data["progress_percentage"] == 50.0
        assert data["selected_audio_track_index"] is None
        assert data["selected_subtitle_track_id"] is None

    async def test_unfavorite_and_unplayed(
        self, client: AsyncClient, db_session: AsyncSession, test_user: User, user_headers
    ):
        item = await _create_media_item(db_session)
        await client.put(
            f"/api/media/{item.guid}/user-data",
            headers=user_headers,
            json={"is_favorite": True, "is_played": True},
        )

        resp = await client.put(
            f"/api/media/{item.guid}/user-data",
            headers=user_headers,
            json={"is_favorite": False, "is_played": False},
        )

        assert resp.status_code == 200
        data = resp.json()
        assert data["is_favorite"] is False
        assert data["is_played"] is False
        assert data["progress_percentage"] == 0.0

    async def test_user_data_commands_update_state(
        self, client: AsyncClient, db_session: AsyncSession, test_user: User, user_headers
    ):
        item = await _create_media_item(db_session)

        played = await client.post(f"/api/media/{item.guid}/played", headers=user_headers)
        assert played.status_code == 200
        assert played.json()["is_played"] is True
        assert played.json()["progress_percentage"] == 100.0

        favorite = await client.post(f"/api/media/{item.guid}/favorite", headers=user_headers)
        assert favorite.status_code == 200
        assert favorite.json()["is_favorite"] is True

        unplayed = await client.delete(f"/api/media/{item.guid}/played", headers=user_headers)
        assert unplayed.status_code == 200
        assert unplayed.json()["is_played"] is False
        assert unplayed.json()["progress_percentage"] == 0.0

        unfavorite = await client.delete(f"/api/media/{item.guid}/favorite", headers=user_headers)
        assert unfavorite.status_code == 200
        assert unfavorite.json()["is_favorite"] is False

    async def test_respects_library_permissions(
        self, client: AsyncClient, db_session: AsyncSession, test_user: User, user_headers
    ):
        test_user.allowed_libraries = []
        item = await _create_media_item(db_session)
        await db_session.commit()

        resp = await client.get(f"/api/media/{item.guid}/user-data", headers=user_headers)

        assert resp.status_code == 403
        preview = await client.get(
            f"/api/media/{item.guid}/user-data?include_description=true",
            headers=user_headers,
        )
        assert preview.status_code == 403

    async def test_respects_parental_controls(
        self, client: AsyncClient, db_session: AsyncSession, test_user: User, user_headers
    ):
        test_user.parental_max_age = 12
        item = await _create_media_item(db_session, min_age=18)
        await db_session.commit()

        resp = await client.get(f"/api/media/{item.guid}/user-data", headers=user_headers)

        assert resp.status_code == 404
        preview = await client.get(
            f"/api/media/{item.guid}/user-data?include_description=true",
            headers=user_headers,
        )
        assert preview.status_code == 404
