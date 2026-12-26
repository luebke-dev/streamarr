"""Reported time is observed time. Playback position, pauses and seeks are not time."""

from datetime import UTC, datetime, timedelta
from unittest.mock import patch
from uuid import uuid4

import pytest
from sqlalchemy import select

from streamarr.modules.media.models.media import MediaItem, MediaType
from streamarr.modules.playback.models.viewing_history import (
    PlaybackSpan,
    ViewingHistory,
)
from streamarr.modules.playback.schemas.activity import PlaybackSample
from streamarr.modules.playback.schemas.statistics import StatisticsQuery
from streamarr.modules.playback.services.activity import record_activity
from streamarr.modules.playback.services.statistics import playback_statistics
from streamarr.modules.users.services.permission import PermissionService

ME = "/api/viewing-history/stats?days=7"
ALL = "/api/users/stats"


async def _start(db, owner, *, title="Test", kind=MediaType.MOVIES, when=None, age=0):
    item = MediaItem(guid=uuid4(), media_type=kind, title=title, min_age=age)
    db.add(item)
    row = ViewingHistory(
        guid=uuid4(),
        user_guid=owner.guid,
        media_item_guid=item.guid,
        progress_seconds=3600,
        last_watched_at=when or datetime.now(UTC),
    )
    db.add(row)
    await db.commit()
    return row


async def test_reports_require_the_right_account(
    client, db_session, test_user, test_superuser, admin_headers, user_headers
):
    await _start(db_session, test_user, title="My film")
    await _start(db_session, test_superuser, title="Someone else's film")
    assert (await client.get(ALL)).status_code == 401
    assert (await client.get(ALL, headers=user_headers)).status_code == 403
    target = f"/api/users/{test_user.guid}/stats?days=7"
    assert (await client.get(target, headers=user_headers)).status_code == 403
    assert (
        await client.get(ME + f"&user_guid={test_superuser.guid}", headers=user_headers)
    ).status_code == 422
    for extra in ["&timezone=InvalidZone", "&library=unknown"]:
        assert (await client.get(ME + extra, headers=user_headers)).status_code == 422
    assert (
        await client.get(ALL + "?days=2000", headers=admin_headers)
    ).status_code == 422
    mine = await client.get(ME, headers=user_headers)
    assert mine.status_code == 200 and "no-store" in mine.headers["cache-control"]
    assert "Someone else" not in mine.text
    data = mine.json()
    assert data["plays"] == 1 and data["seconds"] == 0 and data["delivery"] == []
    assert data["longest"] == [] and data["seconds_by_library"] == {}
    assert data["popular"][0]["name"] == "My film"
    assert data["users"] is None and data["top_users"] is None
    own_admin = await client.get(target, headers=admin_headers)
    assert own_admin.status_code == 200 and data == own_admin.json()
    server = await client.get(ALL, headers=admin_headers)
    assert server.status_code == 200
    assert server.json()["users"] == 2
    assert len(server.json()["top_users"]) == 2 and test_user.email not in server.text


async def test_visibility_filter_and_library(
    client, db_session, test_user, user_headers
):
    test_user.parental_max_age = 10
    await _start(db_session, test_user, title="Hidden", age=16)
    await _start(db_session, test_user, title="Music", kind=MediaType.SONGS)
    await _start(db_session, test_user, title="Book", kind=MediaType.BOOKS)
    row = await _start(db_session, test_user, title="Audiobook", kind=MediaType.BOOKS)
    row.extra_data = '{"cfi":"audio:chapter:36"}'
    await db_session.commit()
    res = await client.get(ME, headers=user_headers)
    assert res.status_code == 200
    data = res.json()
    assert "Hidden" not in res.text
    assert data["plays"] == 3 and set(data["libraries"]) == {
        "music",
        "books",
        "audiobooks",
    }
    assert set(data["activity_by_library"]) == set(data["libraries"])
    assert not any("movies" in day["libraries"] for day in data["timeline"])
    selection = (await client.get(ME + "&library=music", headers=user_headers)).json()
    assert set(selection["activity_by_library"]) == {"music"}
    assert selection["top_users"] is None
    assert selection["titles"] == 1 and selection["popular"][0]["name"] == "Music"


async def test_time_is_bounded_and_balanced_across_route_changes(db_session, test_user):
    now = datetime(2026, 1, 7, 9, 0, tzinfo=UTC)
    row = await _start(db_session, test_user, when=now)
    start = now - timedelta(seconds=400)

    async def send(elapsed, position, event="progress", route="direct"):
        await record_activity(
            db_session,
            row,
            PlaybackSample(
                client="browser",
                method="direct_play",
                connection=route,
                stream_resolution="1280X720",
                display_resolution="1920×1080",
                video_codec="avc1.42",
                audio_codec="audio/mp4a.40.2",
            ),
            now=start + timedelta(seconds=elapsed),
            position=position,
            event=event,
        )
        await db_session.flush()

    await send(0, 0, "start")
    await send(30, 30)
    await send(31, 3000, "seek")
    await send(45, 3014, "pause")
    await send(90, 3014, "resume")
    await send(100, 3024, route="link")
    await send(120, 3044, "stop", "link")
    await send(130, 3054)
    await send(240, 3164)
    await send(270, 3164)
    await send(275, 5, "stop")
    await db_session.commit()
    result = await playback_statistics(
        db_session,
        StatisticsQuery(days=7),
        viewer=test_user,
        permissions=await PermissionService(db_session).resolve_user_permissions(
            test_user.guid
        ),
        owner=test_user.guid,
        now=now,
    )
    assert result.seconds == 74 and result.measured_plays == 1 and result.plays == 1
    assert sum(map(sum, result.activity)) == 1 and result.peak == 1
    tech = {d.connection: d for d in result.delivery}
    assert tech["link"].seconds == 20 and tech["direct"].seconds == 54
    values = tech["all"].dimensions
    assert values["display_resolution"][0].value == "1920x1080"
    assert values["stream_resolution"][0].value == "1280x720"
    assert (
        values["video_codec"][0].value == "h264"
        and values["audio_codec"][0].value == "aac"
    )
    assert values["audio_codec"][0].seconds == 74


async def test_server_overlaps_range_boundaries_and_summer_time(
    db_session, test_user, test_superuser
):
    # Local midnight in Berlin is 23:00 UTC on the March clock-change night.
    end = datetime(2026, 3, 29, 4, 0, tzinfo=UTC)
    first = await _start(db_session, test_user, when=end)
    second = ViewingHistory(
        guid=uuid4(),
        user_guid=test_superuser.guid,
        media_item_guid=first.media_item_guid,
        progress_seconds=50,
        last_watched_at=end,
        is_completed=True,
    )
    db_session.add(second)
    start = datetime(2026, 3, 28, 23, 0, tzinfo=UTC)
    for row, a, b in [
        (first, -10, 10),
        (first, 10, 40),
        (second, 8, 15),
        (second, 40, 60),
    ]:
        db_session.add(
            PlaybackSpan(
                history_guid=row.guid,
                started_at=start + timedelta(seconds=a),
                ended_at=start + timedelta(seconds=b),
            )
        )
    await db_session.commit()

    async def run(days, now):
        return await playback_statistics(
            db_session,
            StatisticsQuery(days=days, timezone="Europe/Berlin"),
            owner=None,
            viewer=test_superuser,
            now=now,
        )

    today = await run(1, end)
    assert today.seconds == 67 and today.titles == 1 and today.plays == 2
    assert today.completed == 1 and today.peak == 2 and today.active_days == 1
    assert today.popular[0].viewers == 2 and today.users == 2
    assert today.activity[6][0] == 2
    yesterday = await run(2, end)
    assert [b.seconds for b in yesterday.timeline] == [10, 67]
    assert [b.plays for b in yesterday.timeline] == [1, 1]
    assert yesterday.seconds == 77 and yesterday.active_days == 2
    no_data = await run(1, end + timedelta(days=1))
    assert no_data.plays == no_data.seconds == 0


async def test_library_splits_reconcile_across_routes_users_and_midnight(
    db_session, test_superuser, test_user
):
    midnight = datetime(2026, 6, 6, tzinfo=UTC)
    now = midnight + timedelta(minutes=5)
    film = await _start(db_session, test_user, when=now)
    song = await _start(db_session, test_user, kind=MediaType.SONGS, when=now)
    game = await _start(db_session, test_superuser, kind=MediaType.GAMES, when=now)
    for row, left, right, route in [
        (film, -5, 5, "direct"),
        (film, 6, 11.6, "turn"),
        (song, 15, 20.6, "direct"),
        (game, 4, 17, "turn"),
    ]:
        db_session.add(
            PlaybackSpan(
                history_guid=row.guid,
                started_at=midnight + timedelta(seconds=left),
                ended_at=midnight + timedelta(seconds=right),
                client="desktop",
                connection=route,
                audio_codec="aac",
            )
        )
    await db_session.commit()
    report = await playback_statistics(
        db_session, StatisticsQuery(days=2), owner=None, viewer=test_superuser, now=now
    )
    assert report.plays == 3 and report.seconds == 34
    assert [day.plays for day in report.timeline] == [1, 2]
    assert report.timeline[0].libraries["movies"].seconds == 5
    assert report.timeline[1].libraries["movies"].plays == 0
    assert report.activity_by_library["movies"][4][23] == 1
    assert report.activity_by_library["games"][5][0] == 1
    assert report.activity[5][0] == 2
    assert report.seconds_by_library["movies"][4][23] == 5
    assert report.seconds_by_library["movies"][5][0] == 11
    assert report.seconds_by_library["games"][5][0] == 13
    for lib, totals in report.libraries.items():
        assert sum(map(sum, report.seconds_by_library[lib])) == totals.seconds
    assert sum(day.seconds for day in report.timeline) == report.seconds
    assert report.top_users is not None
    assert set(report.top_users[0].libraries) == {"movies", "music"}
    assert set(report.top_users[1].libraries) == {"games"}
    for bucket in [report, *report.timeline, *report.top_users]:
        assert sum(b.plays for b in bucket.libraries.values()) == bucket.plays
        assert sum(b.seconds for b in bucket.libraries.values()) == bucket.seconds
    routes = {route.connection: route for route in report.delivery}
    assert routes["direct"].library_seconds == {"movies": 10, "music": 6}
    assert routes["turn"].library_seconds == {"movies": 6, "games": 13}
    for route in routes.values():
        assert sum(route.library_seconds.values()) == route.seconds
        for dimension in ("client", "audio_codec"):
            assert (
                route.dimensions[dimension][0].library_seconds == route.library_seconds
            )


@pytest.mark.parametrize(
    ("month", "day", "hours"),
    [(3, 29, [900, 0, 3600, 900]), (10, 25, [0, 4500, 900, 0])],
)
async def test_time_by_hour_uses_real_seconds_across_clock_changes(
    db_session, test_superuser, month, day, hours
):
    start = datetime(2026, month, day, 0, 45, tzinfo=UTC)
    end = start + timedelta(minutes=90)
    row = await _start(db_session, test_superuser, when=start, kind=MediaType.GAMES)
    db_session.add(PlaybackSpan(history_guid=row.guid, started_at=start, ended_at=end))
    await db_session.commit()
    report = await playback_statistics(
        db_session,
        StatisticsQuery(days=1, timezone="Europe/Berlin"),
        owner=test_superuser.guid,
        viewer=test_superuser,
        now=end,
    )
    assert report.seconds_by_library["games"][6][1:5] == hours
    assert report.seconds == 5400 == report.timeline[0].seconds
    assert sum(map(sum, report.activity)) == 1


async def test_game_time_only_counts_confirmed_intervals_and_ranks_before_short_plays(
    db_session, test_superuser
):
    now = datetime(2026, 8, 1, 21, 35, tzinfo=UTC)
    # Older games can have hours of parked session time but no observations.
    for i in range(11):
        await _start(
            db_session, test_superuser, kind=MediaType.GAMES, title=f"A{i}", when=now
        )
    row = await _start(
        db_session, test_superuser, kind=MediaType.GAMES, title="Z", when=now
    )
    for minute, event in [
        (0, "start"),
        (1, "stop"),
        (8, "start"),
        (9, "progress"),
        (10, "stop"),
    ]:
        await record_activity(
            db_session,
            row,
            PlaybackSample(method="game", client="desktop"),
            now=now - timedelta(minutes=10 - minute),
            position=minute * 60,
            event=event,
        )
        await db_session.flush()
    await db_session.commit()
    result = await playback_statistics(
        db_session,
        StatisticsQuery(days=7, library="games", timezone="Asia/Kathmandu"),
        owner=test_superuser.guid,
        viewer=test_superuser,
        now=now,
    )
    assert result.plays == 12 and result.measured_plays == 1
    assert result.seconds == result.libraries["games"].seconds == 180
    assert result.seconds_by_library["games"][6][3] == 180
    assert [(r.name, r.seconds) for r in result.longest] == [("Z", 180)]
    assert len(result.popular) == 10


async def test_video_telemetry_filters_unknown_fields_and_uses_actual_path(
    db_session, client, user_headers
):
    item = MediaItem(guid=uuid4(), media_type=MediaType.MOVIES, title="Film")
    db_session.add(item)
    await db_session.commit()
    report = await client.post(
        f"/api/viewing-history/{item.guid}/playing",
        headers=user_headers,
        json={
            "position_seconds": 90,
            "duration_seconds": 1000,
            "telemetry": {
                "client": "desktop",
                "method": "transcode",
                "video_codec": "unknown-text",
                "stream_resolution": "arbitrary",
                "audio_codec": "E-AC-3",
                "connection": "turn",
                "ip": "private",
            },
        },
    )
    assert report.status_code == 200
    span = (await db_session.scalars(select(PlaybackSpan))).one()
    assert span.video_codec is None and span.audio_codec == "eac3"
    assert span.stream_resolution is None and span.client == "desktop"
    assert span.connection == "direct" and "ip" not in vars(span)
    assert (
        await client.delete(
            "/api/viewing-history/" + report.json()["history"]["guid"],
            headers=user_headers,
        )
    ).status_code == 204
    assert (await client.get(ME, headers=user_headers)).json()["plays"] == 0


@pytest.mark.parametrize(
    ("method", "via_link", "result"),
    [
        ("direct_play", True, "link"),
        ("direct_play", False, "direct"),
        ("offline", True, "offline"),
    ],
)
def test_transport(method, via_link, result):
    sample = PlaybackSample(method=method, network="wifi").media_path(via_link=via_link)
    assert sample.connection == result
    if method == "offline":
        assert sample.network is None


def test_game_uses_webrtc_transport_of_the_controlling_device():
    from streamarr.modules.gaming.routes.coordinator import SessionContext, _game_sample

    owner = uuid4()
    body = SessionContext.model_validate(
        {
            "session_id": "test-game",
            "device": {"id": owner, "kind": "desktop"},
            "resolution": "2560×1440",
            "fps": 60,
            "ping": 3,
            "loss": 0,
            "codec": "video/H265",
            "telemetry": {
                "connection": "turn",
                "audio_codec": "audio/opus",
                "client": "browser",
            },
        }
    )
    assert _game_sample(body, {"owner": str(uuid4())}) is None
    own = _game_sample(body, {"owner": str(owner)})
    assert own.client == "desktop" and own.method == "game"
    assert own.video_codec == "hevc" and own.stream_resolution == "2560x1440"
    assert own.connection == "turn" and own.audio_codec == "opus"


async def test_game_reports_only_connected_minutes_after_rejoining(
    db_session, client, user_headers, test_user, game_media
):
    from streamarr.modules.gaming.services.session_control import record_game_start

    session = uuid4().hex[:16]
    device = {"id": str(uuid4()), "kind": "desktop"}
    await record_game_start(db_session, session, test_user.guid, game_media.guid)
    start = datetime.now(UTC) - timedelta(minutes=12)
    meta = {
        "user_id": str(test_user.guid),
        "media_id": str(game_media.guid),
        "started_at": start.timestamp(),
    }
    route = "streamarr.modules.gaming.routes.coordinator"
    history = "streamarr.modules.playback.services.viewing_history"
    with (
        patch(f"{route}.get_session_record", return_value=meta),
        patch(f"{route}.time") as clock,
        patch(f"{history}.datetime") as db_clock,
    ):
        for minute, action in [(1, "join"), (2, "leave"), (9, "join"), (10, "leave")]:
            now = start + timedelta(minutes=minute)
            clock.time.return_value = now.timestamp()
            db_clock.now.return_value = now
            response = await client.post(
                "/api/coordinator/sessions/context",
                headers=user_headers,
                json={
                    "session_id": session,
                    "device": {**device, "action": action},
                    "resolution": "1920x1080",
                    "fps": 60,
                    "ping": 4,
                    "loss": 0,
                    "telemetry": {"connection": "direct"},
                },
            )
            assert response.status_code == 200
    stats = (await client.get(ME + "&library=games", headers=user_headers)).json()
    assert stats["plays"] == stats["measured_plays"] == 1
    assert stats["seconds"] == stats["longest"][0]["seconds"] == 120
    assert sum(map(sum, stats["seconds_by_library"]["games"])) == 120


async def test_paused_seek_does_not_count_as_active_playback(
    client, db_session, test_user, user_headers
):
    title = await _start(db_session, test_user)
    path = f"/api/viewing-history/{title.media_item_guid}/progress"
    payload = {
        "client_session_id": "viewer",
        "position_seconds": 200,
        "duration_seconds": 1000,
        "telemetry": {"method": "direct_stream"},
        "event_name": "seek",
        "is_paused": True,
    }
    paused = await client.post(path, headers=user_headers, json=payload)
    assert paused.status_code == 200 and paused.json()["event_name"] == "pause"
    assert not list(await db_session.scalars(select(PlaybackSpan)))
    payload.update(is_paused=False, event_name="resume")
    resumed = await client.post(path, headers=user_headers, json=payload)
    assert resumed.status_code == 200 and resumed.json()["event_name"] == "resume"
    assert (
        await db_session.scalars(select(PlaybackSpan))
    ).one().method == "direct_stream"
    payload["event_name"] = "finish"
    assert (
        await client.post(path, headers=user_headers, json=payload)
    ).status_code == 422
