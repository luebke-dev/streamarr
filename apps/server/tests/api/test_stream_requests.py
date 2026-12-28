"""A review grants just one server-bound stream, never catalog or offline access."""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from streamarr.modules.acquisition.models.media_watch import StreamAccessRequest
from streamarr.modules.acquisition.services import (
    review_alerts,
    stream_grants,
    stream_requests,
)
from streamarr.modules.media.models.media import MediaItem, MediaType
from streamarr.modules.media.services.media_access import (
    can_discover_media,
    can_read_media,
    require_media_offline_access,
    require_media_play_access,
    visible_items,
)
from streamarr.modules.notifications.models.notification import Notification
from streamarr.modules.playback.services.session import PlaybackSessionService
from streamarr.modules.users.services.permission import PermissionService

from .test_media_api import _create_media_item

BASE = "/api/acquisition"
pytestmark = pytest.mark.usefixtures("review_permissions")


@pytest.fixture(autouse=True)
def push(monkeypatch):
    wake = AsyncMock()
    monkeypatch.setattr(review_alerts, "_wake", wake)
    return wake


async def test_visible_locked_is_only_metadata(
    client, db_session, test_user, user_headers
):
    test_user.parental_max_age = 16
    test_user.request_access = True
    test_user.library_rules = {"movies": {"show_restricted": True}}
    movie = await _create_media_item(
        db_session, min_age=18, extra_data={"private": "internal"}
    )
    p = await PermissionService(db_session).resolve_user_permissions(test_user.guid)
    assert can_discover_media(test_user, p, movie) and not can_read_media(
        test_user, p, movie
    )
    assert (
        await db_session.scalar(visible_items(select(MediaItem.guid), test_user, p))
        == movie.guid
    )
    assert not await db_session.scalar(
        visible_items(select(MediaItem.guid), test_user, p, metadata=False)
    )
    result = await client.get(f"/api/media/{movie.guid}", headers=user_headers)
    assert result.status_code == 200
    data = result.json()
    assert data["playback_denial"] == "age" and data["may_request_access"]
    assert data["files"] == [] and data["releases"] == [] and not data["extra_data"]
    availability = f"/api/media/{movie.guid}/availability"
    side = (await client.get(availability, headers=user_headers)).json()
    assert side["status"] == "restricted" and side["access"] == {
        "reason": "age",
        "state": "request",
    }
    test_user.request_access = False
    await db_session.commit()
    assert (await client.get(availability, headers=user_headers)).json()["access"][
        "state"
    ] == "locked"
    test_user.request_access = True
    await db_session.commit()
    assert (
        await client.post(f"/api/play/{movie.guid}", headers=user_headers)
    ).status_code == 403
    test_user.library_rules = {
        "movies": {"show_restricted": True, "block": [str(movie.guid)]}
    }
    await db_session.commit()
    assert (
        await client.get(f"/api/media/{movie.guid}", headers=user_headers)
    ).status_code == 404
    assert (
        await client.post(f"{BASE}/item/{movie.guid}/access", headers=user_headers)
    ).status_code == 404


async def test_single_review_api(
    client,
    db_session,
    test_user,
    test_superuser,
    admin_headers,
    user_headers,
    monkeypatch,
    push,
):
    test_user.parental_max_age = 6
    movie = await _create_media_item(db_session, min_age=18)
    url = f"{BASE}/item/{movie.guid}/access"
    assert (await client.post(url, headers=user_headers)).status_code == 403
    test_user.request_access = True
    await db_session.commit()
    submitted = await client.post(url, headers=user_headers)
    assert submitted.status_code == 200
    entry = submitted.json()
    assert entry["status"] == "pending" and entry["title"] is None
    assert (await client.post(url, headers=user_headers)).json()["guid"] == entry[
        "guid"
    ]
    assert push.await_count == 1 and push.await_args.args[0] == test_superuser.guid
    alert = await db_session.scalar(
        select(Notification).where(Notification.user_id == test_superuser.guid)
    )
    assert alert.extra_data == '{"review": "admin_requests"}'
    endpoint = f"{BASE}/access/{entry['guid']}"
    assert (
        await client.post(endpoint, headers=user_headers, json={"action": "approve"})
    ).status_code == 403
    assert (
        await client.post(
            endpoint, headers=admin_headers, json={"action": "approve", "minutes": 1}
        )
    ).status_code == 422
    assert (
        await client.post(endpoint, headers=admin_headers, json={"action": "approve"})
    ).json()["status"] == "approved"
    assert (
        await client.post(endpoint, headers=admin_headers, json={"action": "approve"})
    ).status_code == 409
    rows = (await client.get(BASE + "/access", headers=user_headers)).json()
    assert rows[0]["title"] == movie.title and not rows[0]["requested_by"]
    grant_id = UUID(entry["guid"])
    assert "stream_ref" not in rows[0]
    play = f"/api/play/{movie.guid}?access_request={grant_id}"
    issued = []

    async def playback(self, media_id, current_user, permissions, request):
        assert isinstance(self, PlaybackSessionService) and request is not None
        require_media_play_access(current_user, permissions, movie)
        with pytest.raises(HTTPException):
            require_media_offline_access(current_user, permissions, movie)
        issued.append(media_id)
        return {"status": "ready", "token": "first-test-token"}

    monkeypatch.setattr(PlaybackSessionService, "play_media", playback)
    assert (await client.post(play, headers=user_headers)).status_code == 200
    assert (await client.post(play, headers=user_headers)).status_code == 409
    assert issued == [movie.guid]

    async def report(session: str, event: str):
        return await client.post(
            "/api/viewing-history/playstate",
            headers=user_headers,
            json={
                "content_guid": str(movie.guid),
                "progress_seconds": 3600 if event == "finish" else 85,
                "duration_seconds": 3600,
                "is_playing": event == "progress",
                "event_name": event,
                "client_session_id": session,
            },
        )

    assert (await report("wrong-session", "finish")).status_code == 404
    progress = await report("first-test-token", "progress")
    assert (
        progress.status_code == 200
        and progress.json()["history"]["progress_seconds"] == 85
    )
    assert (await report("first-test-token", "pause")).status_code == 200
    finished = await report("first-test-token", "finish")
    assert finished.status_code == 200
    assert finished.json()["history"]["progress_percentage"] == 100
    assert (await report("first-test-token", "progress")).status_code == 403
    assert (
        await client.post(endpoint + "/finish", headers=user_headers)
    ).status_code == 204
    assert (await client.post(play, headers=user_headers)).status_code == 409


async def test_one_session_bound_and_rechecked_after_change(
    db_session, test_user, test_superuser, test_user2
):
    owner = test_user
    owner.request_access = True
    owner.max_game_streams = 1
    owner.library_rules = {"games": {"only_allowed": True}}
    game = await _create_media_item(db_session, media_type=MediaType.GAMES)
    db_session.add(game)
    service = PermissionService(db_session)
    p = await service.resolve_user_permissions(owner.guid)
    assert p.max_game_streams > 0
    req = await stream_requests.submit(db_session, owner, p, game.guid)
    choice = stream_requests.ReviewDecision(action="approve", minutes=12)
    with pytest.raises(HTTPException):
        await stream_requests.decide(
            db_session,
            test_superuser,
            req.guid,
            stream_requests.ReviewDecision(action="approve"),
        )
    await stream_requests.decide(db_session, test_superuser, req.guid, choice)
    with pytest.raises(HTTPException):
        await stream_grants.approval(
            db_session, test_user2, p, game.guid, req.guid, game=True
        )
    with pytest.raises(HTTPException):
        await stream_grants.approval(db_session, owner, p, uuid4(), req.guid, game=True)
    item_id = game.guid
    async with stream_grants.admission(
        db_session, owner, p, item_id, req.guid, game=True
    ) as ticket:
        require_media_play_access(owner, ticket.permissions, game)
        with pytest.raises(HTTPException):
            await stream_grants.approval(
                db_session, owner, p, item_id, req.guid, game=True
            )
        await ticket.bind(db_session, "game:test1", "test1")
    valid = await stream_grants.for_stream(db_session, owner, p, game, "game:test1")
    require_media_play_access(owner, valid, game)
    other = await stream_grants.for_stream(db_session, owner, p, game, "game:other")
    with pytest.raises(HTTPException):
        require_media_play_access(owner, other, game)
    row = await db_session.get(StreamAccessRequest, req.guid)
    assert row.expires_at - row.started_at == timedelta(minutes=12)
    owner.library_rules = {"games": {"block": [str(game.guid)]}}
    await db_session.commit()
    changed = await service.resolve_user_permissions(owner.guid)
    with pytest.raises(HTTPException):
        await stream_grants.for_stream(db_session, owner, changed, game, "game:test1")
    row.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    await db_session.commit()
    with pytest.raises(HTTPException):
        await stream_grants.for_stream(db_session, owner, p, game, "game:test1")


async def test_independent_request_switches_and_credit(
    client, db_session, test_user, test_superuser, admin_headers, user_headers, push
):
    assert test_superuser.is_superuser
    from streamarr.modules.users.services.library_usage import record_usage

    now = datetime.now(UTC)
    tomorrow = (now.weekday() + 2) % 7
    test_user.request_access = True
    test_user.library_rules = {
        "games": {
            "time": {
                "windows": [{"days": [tomorrow], "start": "12:00", "end": "13:00"}],
                "budgets": [{"period": "rolling", "minutes": 1, "period_minutes": 120}],
            }
        }
    }
    test_user.max_game_streams = 1
    await record_usage(
        db_session, test_user.guid, {"games": (now - timedelta(seconds=70), now)}
    )
    await db_session.commit()
    time_url = BASE + "/time/games/"
    budget = time_url + "budget_exhausted"
    window = time_url + "outside_hours"
    assert (await client.post(budget, headers=user_headers)).status_code == 403
    assert not push.called
    test_user.request_time = True
    test_user.request_access = False
    await db_session.commit()
    entry = (await client.post(budget, headers=user_headers)).json()
    assert (
        entry["status"] == "pending"
        and entry["library"] == "games"
        and not entry["media_item_guid"]
    )
    assert (await client.post(budget, headers=user_headers)).json()["guid"] == entry[
        "guid"
    ]
    assert push.await_count == 1
    grants = BASE + "/access/"
    decision = {"action": "approve", "minutes": 20}
    assert (
        await client.post(grants + entry["guid"], headers=admin_headers, json=decision)
    ).json()["status"] == "active"

    async def current():
        p = await PermissionService(db_session).resolve_user_permissions(test_user.guid)
        return p.library_time["games"]

    state = await current()
    assert state.reason == "outside_hours" and state.extra_seconds == 1200
    assert (await client.post(window, headers=user_headers)).status_code == 403
    test_user.request_outside_hours = True
    await db_session.commit()
    result = await client.post(window, headers=user_headers)
    assert result.status_code == 200, result.text
    outside = result.json()
    assert (
        await client.post(
            grants + outside["guid"], headers=admin_headers, json=decision
        )
    ).json()["status"] == "active"
    state = await current()
    assert (
        state.allowed and state.window_until and 1190 <= state.remaining_seconds <= 1200
    )
    assert (
        await client.post(grants + outside["guid"] + "/finish", headers=user_headers)
    ).status_code == 404
    assert (
        await client.post(
            grants + entry["guid"], headers=admin_headers, json={"action": "revoke"}
        )
    ).status_code == 200
    state = await current()
    assert (
        state.reason == "budget_exhausted"
        and state.window_until
        and not state.extra_seconds
    )


def test_library_minutes_are_not_elapsed_wall_time():
    from streamarr.modules.users.schemas.library_rules import LibraryTime
    from streamarr.modules.users.services.library_time import time_status

    t = datetime(2026, 1, 1, 20, tzinfo=UTC)
    clocks = [
        LibraryTime.model_validate(
            {"timezone": "UTC", "budgets": [{"period": "week", "minutes": 180}]}
        )
    ]
    past = [(t - timedelta(hours=3), t)]
    credit = (t, t + timedelta(days=2), 0, 1200)
    play = [
        (t, t + timedelta(minutes=5)),
        (t + timedelta(minutes=2), t + timedelta(minutes=5)),
    ]
    state = time_status(clocks, t + timedelta(hours=1), past + play, extra=credit)
    assert state.allowed and state.remaining_seconds == 900
    assert not time_status(
        clocks, t + timedelta(days=2), past + play, extra=credit
    ).allowed
