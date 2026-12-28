"""Library policy is shared by direct access, browsing, parties and remote clients."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import aliased

from streamarr.modules.media.models.media import MediaItem, MediaType
from streamarr.modules.media.services.media_access import (
    can_read_media,
    require_media_offline_access,
    require_media_play_access,
    visible_items,
)
from streamarr.modules.users.models.group import Group, UserGroupLink
from streamarr.modules.users.models.usage import LibraryUsage
from streamarr.modules.users.schemas.library_rules import (
    LibraryTime,
    RuleSource,
    UsageBudget,
)
from streamarr.modules.users.services.library_time import (
    effective_times,
    period_bounds,
    time_status,
    window_remaining,
)
from streamarr.modules.users.services.library_usage import read_times, record_usage
from streamarr.modules.users.services.permission import PermissionService
from streamarr.modules.watchparty.services.access import _allowed_types

from .test_media_api import _create_media_item

ALL_DAYS = list(range(7))
WEEKLY = {"minutes": 180, "period": "week"}
EVENINGS = {"days": ALL_DAYS, "start": "19:00", "end": "21:00"}
BERLIN = "Europe/Berlin"


def schedule(windows=None, budgets=None):
    return LibraryTime.model_validate(
        {"timezone": BERLIN, "windows": windows or [], "budgets": budgets or []}
    )


def time(value: str) -> datetime:
    return datetime.fromisoformat(value).replace(tzinfo=UTC)


def test_combined_three_hours_and_evening_hours():
    rule = schedule([EVENINGS], [WEEKLY])
    now = time("2026-12-30 18:00")
    usage = [(now - timedelta(days=1, minutes=150), now - timedelta(days=1))]
    status = time_status([rule], now, usage)
    assert status.allowed and status.remaining_seconds == 1800
    assert status.budgets[0].remaining_seconds == 1800
    assert (
        time_status([rule], time("2026-12-30 20:00"), usage).reason == "outside_hours"
    )
    assert (
        time_status(
            [rule],
            now + timedelta(minutes=30),
            [*usage, (now, now + timedelta(minutes=30))],
        ).reason
        == "budget_exhausted"
    )
    assert (
        time_status([rule], time("2027-01-04 18:00"), usage).remaining_seconds == 7200
    )


def test_overlapping_overnight_windows_and_daylight_saving():
    sunday = {"days": [6], "start": "00:00", "end": "04:00"}
    rule = schedule([sunday])
    assert window_remaining(rule, time("2026-03-28 23:00")) == 3 * 3600
    assert window_remaining(rule, time("2026-10-24 22:00")) == 5 * 3600
    rule = schedule(
        [
            {"days": [6], "start": "23:30", "end": "01:00"},
            {"days": [0], "start": "00:30", "end": "01:05"},
        ]
    )
    assert window_remaining(rule, time("2026-12-27 22:45")) == 80 * 60
    assert window_remaining(rule, time("2026-12-28 00:05")) == 0
    assert (
        window_remaining(
            schedule([{**EVENINGS, "start": "00:00", "end": "24:00"}]),
            time("2026-12-27 22:45"),
        )
        is None
    )


def test_periods_follow_local_calendar_and_actual_minutes():
    start, end = period_bounds(
        UsageBudget(period="day", minutes=20), time("2026-03-29 12:00"), BERLIN
    )
    assert end - start == timedelta(hours=23)
    assert period_bounds(
        UsageBudget(period="month", minutes=20), time("2026-10-31 23:05"), BERLIN
    ) == (time("2026-10-31 23:00"), time("2026-11-30 23:00"))
    clock = schedule(
        budgets=[{"period": "rolling", "minutes": 60, "period_minutes": 120}]
    )
    now = time("2026-12-30 22:00")
    usage = [
        (now - timedelta(hours=3), now - timedelta(minutes=90)),
        (now - timedelta(minutes=100), now - timedelta(minutes=81)),
    ]
    assert time_status([clock], now, usage).remaining_seconds == 21 * 60


def test_direct_time_replaces_only_that_library_not_an_inherited_age_or_list():
    group = RuleSource.model_validate(
        {
            "group": "A",
            "rules": {
                "games": {"time": {"windows": [EVENINGS]}},
                "music": {"time": {"budgets": [WEEKLY]}},
            },
        }
    )
    group2 = RuleSource.model_validate(
        {"group": "B", "rules": {"games": {"time": {"budgets": [WEEKLY]}}}}
    )
    personal = RuleSource.model_validate(
        {"rules": {"games": {"block": [str(uuid4())]}}}
    )
    assert len(effective_times([group, personal, group2])["games"]) == 2
    direct = RuleSource.model_validate(
        {"rules": {"games": {"time": {"budgets": [{"period": "day", "minutes": 8}]}}}}
    )
    merged = effective_times([direct, group, group2])
    assert len(merged["games"]) == 1 and merged["games"][0].budgets[0].minutes == 8
    assert merged["music"][0].budgets[0].minutes == 180
    unlimited = RuleSource.model_validate({"rules": {"games": {"time": {}}}})
    assert set(effective_times([group, unlimited, group2])) == {"music"}


@pytest.mark.parametrize(
    "data",
    [
        {"timezone": "../outside"},
        {"timezone": "unknown/timezone"},
        {"windows": [{**EVENINGS, "end": "24:01"}]},
        {"windows": [{**EVENINGS, "days": [7]}]},
        {"windows": [{**EVENINGS, "end": "19:00"}]},
        {"budgets": [WEEKLY, WEEKLY]},
        {"budgets": [{"period": "rolling", "minutes": 10}]},
        {"budgets": [{"period": "rolling", "minutes": 121, "period_minutes": 120}]},
        {"budgets": [{"period": "day", "minutes": 0}]},
    ],
)
def test_invalid_clocks_are_rejected(data):
    with pytest.raises(ValidationError):
        LibraryTime.model_validate(data)


async def test_usage_unions_handoffs_without_history(db_session, test_user, test_user2):
    owner = test_user.guid
    now = time("2026-12-30 18:00")
    for start, end in [(0, 40), (30, 60), (30, 60), (90, 100), (50, 92)]:
        await record_usage(
            db_session,
            owner,
            {"games": (now + timedelta(seconds=start), now + timedelta(seconds=end))},
        )
        await db_session.commit()
    assert len((await db_session.scalars(select(LibraryUsage))).all()) == 1
    clocks = {"games": [schedule(budgets=[{"minutes": 2, "period": "day"}])]}
    assert (await read_times(db_session, owner, clocks, now + timedelta(minutes=2)))[
        "games"
    ].remaining_seconds == 20
    assert (
        await read_times(
            db_session, test_user2.guid, clocks, now + timedelta(minutes=2)
        )
    )["games"].remaining_seconds == 120


@pytest.mark.usefixtures("review_permissions")
async def test_title_decisions_apply_to_both_query_and_object_access(
    db_session, test_user, test_user2
):
    approved = await _create_media_item(db_session, media_type=MediaType.GAMES)
    denied = await _create_media_item(db_session, media_type=MediaType.GAMES, min_age=0)
    unlisted = await _create_media_item(
        db_session, media_type=MediaType.GAMES, min_age=0
    )
    show = await _create_media_item(db_session, media_type=MediaType.SHOWS, min_age=16)
    season = await _create_media_item(
        db_session, media_type=MediaType.SEASONS, parent_guid=show.guid
    )
    episode = await _create_media_item(
        db_session, media_type=MediaType.EPISODES, parent_guid=season.guid
    )
    group = Group(
        guid=uuid4(),
        name="Family",
        allowed_libraries=["games", "series"],
        request_access=True,
        parental_max_age=6,
        library_rules={
            "games": {
                "only_allowed": True,
                "allow": [str(approved.guid), str(denied.guid)],
            },
            "series": {"allow": [str(show.guid)]},
        },
    )
    db_session.add(group)
    await db_session.flush()
    db_session.add(
        UserGroupLink(guid=uuid4(), user_id=test_user.guid, group_id=group.guid)
    )
    test_user.library_rules = {"games": {"block": [str(denied.guid)]}}
    await db_session.commit()
    service = PermissionService(db_session)
    p = await service.resolve_user_permissions(test_user.guid)
    assert p.request_access and p.parental_max_age == 6 and not p.game_launchers_enabled
    assert "title_rules" not in p.model_dump() and "rule_sources" not in p.model_dump()
    cases = [approved, denied, unlisted, show, season, episode]
    expected = {approved.guid, show.guid, season.guid, episode.guid}
    assert {
        item.guid for item in cases if can_read_media(test_user, p, item)
    } == expected
    model = aliased(MediaItem)
    assert (
        set(
            await db_session.scalars(
                visible_items(select(model.guid), test_user, p, model=model)
            )
        )
        == expected
    )
    assert can_read_media(
        test_user2, await service.resolve_user_permissions(test_user2.guid), denied
    )
    assert approved.min_age is None and show.min_age == 16
    test_user.request_access = False
    group.library_rules = {"series": {"block": [str(show.guid)]}}
    await db_session.commit()
    p = await service.resolve_user_permissions(test_user.guid)
    assert not p.request_access
    assert not can_read_media(test_user, p, episode)
    assert not can_read_media(test_user, p, approved)


async def test_time_limit_does_not_hide_the_catalog(db_session, test_user):
    now = datetime.now(UTC)
    test_user.library_rules = {
        "games": {
            "time": {
                "budgets": [{"period": "rolling", "minutes": 1, "period_minutes": 120}]
            }
        }
    }
    await record_usage(
        db_session, test_user.guid, {"games": (now - timedelta(minutes=2), now)}
    )
    game = await _create_media_item(db_session, media_type=MediaType.GAMES)
    video = await _create_media_item(db_session)
    p = await PermissionService(db_session).resolve_user_permissions(test_user.guid)
    assert can_read_media(test_user, p, game)
    assert MediaType.GAMES not in _allowed_types(p)
    for check in [require_media_play_access, require_media_offline_access]:
        with pytest.raises(HTTPException) as exc:
            check(test_user, p, game)
        assert exc.value.status_code == 403 and exc.value.detail == "budget_exhausted"
    require_media_play_access(test_user, p, video)


async def test_only_admin_can_write_valid_rules(
    client, db_session, test_user, user_headers, admin_headers
):
    movie = await _create_media_item(db_session)
    url = f"/api/users/{test_user.guid}/permission-overrides"
    valid = {
        "parental_max_age": 7,
        "library_rules": {"movies": {"allow": [str(movie.guid)]}},
        "request_access": True,
    }
    assert (await client.put(url, headers=user_headers, json=valid)).status_code == 403
    for invalid in [
        {"games": {"block": [str(movie.guid)]}},
        {"movies": {"allow": [str(uuid4())]}},
        {"movies": {"block": [str(movie.guid)], "allow": [str(movie.guid)]}},
    ]:
        assert (
            await client.put(
                url, headers=admin_headers, json={"library_rules": invalid}
            )
        ).status_code == 422
    result = await client.put(url, headers=admin_headers, json=valid)
    assert result.status_code == 200
    assert result.json()["library_rules"]["movies"]["allow"] == [str(movie.guid)]
    assert (
        await client.put(url, headers=admin_headers, json={"library_rules": None})
    ).json()["parental_max_age"] == 7
