"""Server ceilings must hold in searches, requests, the player and active sessions."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from streamarr.modules.acquisition.services import stream_grants, stream_requests
from streamarr.modules.acquisition.services.time_requests import can_request_time
from streamarr.modules.media.models.media import MediaItem
from streamarr.modules.media.services.media_access import (
    can_discover_media,
    can_read_media,
    require_media_play_access,
    visible_items,
)
from streamarr.modules.settings.schemas.settings import (
    PermissionSettingsResponse,
    PermissionSettingsUpdate,
)
from streamarr.modules.users.models.group import Group, UserGroupLink
from streamarr.modules.users.schemas.group import GroupBase
from streamarr.modules.users.schemas.library_rules import RuleSource
from streamarr.modules.users.schemas.user import UserPermissionOverride
from streamarr.modules.users.services.library_sessions import restricted_users
from streamarr.modules.users.services.library_time import effective_times, time_status
from streamarr.modules.users.services.library_usage import record_usage
from streamarr.modules.users.services.permission import (
    PermissionService,
    _account_hours,
)
from streamarr.modules.users.services.server_permissions import KEYS

from .test_media_api import _create_media_item

URL = "/api/settings/permissions"


def test_one_complete_permission_form_contract():
    expected = set(GroupBase.model_fields) - {"name", "description", "is_active"}
    assert expected == set(KEYS) == set(UserPermissionOverride.model_fields)
    assert expected == set(PermissionSettingsResponse.model_fields)
    assert expected == set(PermissionSettingsUpdate.model_fields)


async def test_partial_save_validates_before_applying(
    client, admin_headers, user_headers
):
    assert (await client.get(URL, headers=user_headers)).status_code == 403
    before = (await client.get(URL, headers=admin_headers)).json()
    assert set(before) == set(KEYS)
    assert before["party_join"] and not before["game_launchers_enabled"]
    assert not any(
        before[k] for k in ("request_access", "request_time", "request_outside_hours")
    )
    for data in [
        {"party_join": None},
        {"unexpected": True},
        {"playback_period_minutes": 0},
        {"playback_limit": -1},
        {"library_rules": {"games": {"block": [str(uuid4())]}}},
    ]:
        invalid = await client.put(
            URL, headers=admin_headers, json={"parental_max_age": 7, **data}
        )
        assert invalid.status_code == 422
    assert (await client.get(URL, headers=admin_headers)).json() == before
    change = {
        "parental_max_age": 0,
        "library_rules": {"movies": {"only_allowed": True}},
        "indexer_downloads_limit": 0,
        "favorites_permanent": True,
        "remote_access_enabled": False,
    }
    assert (await client.put(URL, headers=user_headers, json=change)).status_code == 403
    saved = await client.put(URL, headers=admin_headers, json=change)
    assert saved.status_code == 200 and saved.json()["parental_max_age"] == 0
    assert saved.json()["indexer_downloads_limit"] == 0
    assert (await client.get("/api/settings/favorites", headers=admin_headers)).json()[
        "favorites_permanent"
    ]
    reset = await client.put(
        URL,
        headers=admin_headers,
        json={
            "parental_max_age": None,
            "library_rules": None,
            "indexer_downloads_limit": None,
        },
    )
    assert reset.json() == {
        **before,
        "favorites_permanent": True,
        "remote_access_enabled": False,
    }


async def test_server_blocks_personal_requests_party_and_launcher_and_later_reopens(
    db_session, client, admin_headers, test_user, test_user2
):
    account = test_user.guid
    test_user.max_game_streams = 1
    test_user.party_create = True
    test_user.request_time = True
    test_user.request_outside_hours = True
    test_user.request_access = True
    db_session.add(
        Group(
            guid=(group_id := uuid4()),
            name="Team",
            allowed_libraries=["games"],
            max_game_streams=1,
            game_launchers_enabled=True,
        )
    )
    await db_session.flush()
    db_session.add(UserGroupLink(group_id=group_id, user_id=account))
    await db_session.commit()
    assert (
        await client.put(URL, headers=admin_headers, json={"party_join": False})
    ).status_code == 200
    resolve = PermissionService(db_session).resolve_user_permissions
    blocked = await resolve(account)
    assert not any(
        (
            blocked.party_join,
            blocked.party_create,
            blocked.party_control,
            blocked.game_launchers_enabled,
            blocked.request_access,
            blocked.request_time,
            blocked.request_outside_hours,
        )
    )
    assert "party_create" in blocked.server_limits
    change = {
        "party_join": True,
        "request_access": True,
        "request_time": True,
        "game_launchers_enabled": True,
    }
    assert (
        await client.put(URL, headers=admin_headers, json=change)
    ).status_code == 200
    authorized = await resolve(account)
    assert (
        authorized.party_join
        and authorized.request_time
        and authorized.game_launchers_enabled
    )
    assert authorized.request_access and not authorized.request_outside_hours
    other = await resolve(test_user2.guid)
    assert not other.request_access and not other.game_launchers_enabled
    test_user.game_launchers_enabled = False
    await db_session.commit()
    assert not (await resolve(account)).game_launchers_enabled
    test_user.game_launchers_enabled = None
    await db_session.commit()
    assert (await resolve(account)).game_launchers_enabled
    await client.put(URL, headers=admin_headers, json={"parental_max_age": 16})
    assert not (await resolve(account)).game_launchers_enabled


async def test_server_age_list_and_navigation_cannot_be_relaxed(
    db_session, test_user, test_user2, admin_headers, client
):
    films = [await _create_media_item(db_session, min_age=a) for a in (0, 12, 16, 18)]
    first, second, third, fourth = films
    ids = [str(item.guid) for item in films]
    test_user.parental_max_age = 18
    test_user.request_access = True
    test_user.library_rules = {"movies": {"show_restricted": True, "allow": ids}}
    await db_session.commit()
    endpoint = await client.put(
        URL,
        headers=admin_headers,
        json={
            "parental_max_age": 12,
            "request_access": True,
            "library_rules": {"movies": {"show_restricted": False, "block": [ids[0]]}},
        },
    )
    assert endpoint.status_code == 200
    resolve = PermissionService(db_session).resolve_user_permissions
    p = await resolve(test_user.guid)
    assert p.parental_max_age == 12 and p.age_sources[0]["server"]
    assert test_user2.guid in await restricted_users(db_session)
    assert [m for m in films if can_discover_media(test_user, p, m)] == [second]
    assert set(
        await db_session.scalars(visible_items(select(MediaItem.guid), test_user, p))
    ) == {second.guid}
    assert not stream_requests.eligible(test_user, p, third)
    with pytest.raises(HTTPException):
        require_media_play_access(
            test_user, stream_grants.exception(p, third.guid), third
        )
    # A server-level allow can lift its own age check. A per-account list
    # cannot expand what the server expressly permits.
    await client.put(
        URL,
        headers=admin_headers,
        json={
            "library_rules": {
                "movies": {
                    "only_allowed": True,
                    "allow": [ids[2]],
                    "show_restricted": True,
                }
            }
        },
    )
    p = await resolve(test_user.guid)
    assert can_read_media(test_user, p, third)
    for movie in (first, second, fourth):
        assert not can_read_media(test_user, p, movie)
        assert not stream_requests.eligible(test_user, p, movie)
    assert set(
        await db_session.scalars(
            visible_items(select(MediaItem.guid), test_user, p, metadata=False)
        )
    ) == {third.guid}
    assert "server_allow" not in p.model_dump_json()


def test_server_time_survives_direct_override_and_both_extra_grants():
    now = datetime(2026, 1, 7, 20, 59, tzinfo=UTC)
    tomorrow = now + timedelta(days=1)

    def rule(limit):
        return {
            "games": {
                "time": {
                    "windows": [
                        {"days": [now.weekday()], "start": "19:00", "end": "21:00"}
                    ],
                    "budgets": [{"period": "week", "minutes": limit}],
                }
            }
        }

    clocks = effective_times(
        [
            RuleSource(server=True, rules=rule(180)),
            RuleSource(group="team", rules=rule(1)),
            RuleSource(rules={"games": {"time": {}}}),
        ]
    )["games"]
    state = time_status(
        clocks,
        now,
        [(now - timedelta(minutes=177), now)],
        extra=(now, tomorrow, 180, 3600),
        outside_until=tomorrow,
    )
    assert state.window_remaining_seconds == 60 and state.remaining_seconds == 60
    assert state.budget_remaining_seconds == 180 and not state.extra_seconds
    assert set(state.server_limits) == {"outside_hours", "budget_exhausted"}
    closed = time_status(
        clocks, now + timedelta(seconds=60), [], outside_until=tomorrow
    )
    assert not closed.allowed and closed.reason == "outside_hours"


async def test_server_budget_cannot_be_extended_or_removed_by_direct_rule(
    db_session, test_user, client, admin_headers, user_headers
):
    test_user.library_rules = {"movies": {"time": {}}}
    test_user.request_time = True
    server = {
        "movies": {
            "time": {
                "budgets": [{"period": "rolling", "minutes": 1, "period_minutes": 30}]
            }
        }
    }
    saved = await client.put(
        URL, headers=admin_headers, json={"library_rules": server, "request_time": True}
    )
    assert saved.status_code == 200
    now = datetime.now(UTC)
    await record_usage(
        db_session, test_user.guid, {"movies": (now - timedelta(seconds=65), now)}
    )
    await db_session.commit()
    p = await PermissionService(db_session).resolve_user_permissions(test_user.guid)
    assert p.library_time["movies"].reason == "budget_exhausted"
    assert not can_request_time(p, "movies", "budget_exhausted")
    assert (
        await client.post(
            "/api/acquisition/time/movies/budget_exhausted", headers=user_headers
        )
    ).status_code == 403


def test_account_access_hours_intersect_even_if_the_group_is_more_permissive():
    row = {"day_of_week": "monday", "start_hour": 8, "end_hour": 18}
    assert _account_hours([None, [], None]) == ([], True)
    windows, _ = _account_hours([[row], [dict(row, end_hour=20, start_hour=12)]])
    assert windows == [dict(row, start_hour=12)]
    assert _account_hours([[row], [dict(row, day_of_week="tuesday")]]) == ([], False)


async def test_short_server_window_and_longer_personal_rate_both_apply(
    db_session,
    client,
    admin_headers,
    test_user,
):
    test_user.playback_limit = 5
    test_user.playback_period_minutes = 1440
    await db_session.commit()
    assert (
        await client.put(
            URL,
            headers=admin_headers,
            json={
                "playback_limit": 2,
                "playback_period_minutes": 60,
            },
        )
    ).status_code == 200
    permissions = await PermissionService(db_session).resolve_user_permissions(
        test_user.guid
    )
    assert (permissions.playback_limit, permissions.playback_period_minutes) == (
        5,
        1440,
    )
    assert permissions.additional_rate_limits["playback"] == [(2, 60)]
    test_user.playback_limit = 1
    await db_session.commit()
    permissions = await PermissionService(db_session).resolve_user_permissions(
        test_user.guid
    )
    assert permissions.playback_limit == 1
    assert "playback" not in permissions.additional_rate_limits


async def test_platforms_intersect_across_server_groups_and_account(
    db_session,
    client,
    admin_headers,
    test_user,
):
    from streamarr.modules.gaming.services.game_offerings import SETTING

    access = PermissionService(db_session)
    await access.settings.set_many({SETTING: ["Nintendo 64", "Super Nintendo", "pc"]})
    test_user.max_game_streams = 2
    test_user.game_launchers_enabled = True
    for name, slugs in [
        ("A", ["pc", "snes", "n64", "ps2"]),
        ("B", ["n64", "snes", "ps2"]),
    ]:
        group = Group(
            guid=uuid4(),
            name=name,
            allowed_libraries=["games"],
            library_rules={"games": {"platforms": slugs}},
        )
        db_session.add(group)
        await db_session.flush()
        db_session.add(UserGroupLink(group_id=group.guid, user_id=test_user.guid))
    await db_session.commit()
    assert (
        await client.put(
            URL, headers=admin_headers, json={"game_launchers_enabled": True}
        )
    ).status_code == 200
    user = f"/api/users/{test_user.guid}/permission-overrides"
    for payload in [
        {"movies": {"platforms": ["pc"]}},
        {"games": {"platforms": ["unknown"]}},
    ]:
        response = await client.put(
            user, headers=admin_headers, json={"library_rules": payload}
        )
        assert response.status_code == 422
    response = await client.put(
        URL,
        headers=admin_headers,
        json={"library_rules": {"games": {"platforms": ["pc"]}}},
    )
    assert response.status_code == 422
    for systems, expected in [
        (["pc", "snes", "snes", "ps2"], {"snes"}),
        ([], set()),
        (None, {"snes", "n64"}),
    ]:
        response = await client.put(
            user,
            headers=admin_headers,
            json={"library_rules": {"games": {"platforms": systems}}},
        )
        assert response.status_code == 200
        assert response.json()["library_rules"]["games"]["platforms"] == (
            sorted(set(systems)) if systems is not None else None
        )
        # The API request has a separate session from this fixture.
        await db_session.refresh(test_user)
        p = await access.resolve_user_permissions(test_user.guid)
        assert set(p.game_platforms) == expected
        assert not p.game_launchers_enabled
        assert len(p.library_controls["games"]["sources"]) == 3


async def test_denied_platform_blocks_access_and_remote_start_before_dispatch(
    db_session, client, user_headers, test_user, game_media, monkeypatch
):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from streamarr.modules.gaming.routes import coordinator as api
    from streamarr.modules.integrations.services import games

    test_user.library_rules = {"games": {"platforms": ["n64"]}}
    test_user.request_access = True
    test_user.max_game_streams = 1
    await db_session.commit()
    p = await PermissionService(db_session).resolve_user_permissions(test_user.guid)
    available = await client.get(
        f"/api/media/{game_media.guid}/availability", headers=user_headers
    )
    assert available.status_code == 200
    assert available.json()["access"] == {"state": "locked", "reason": "platform"}
    launch = AsyncMock()
    monkeypatch.setattr(api, "launch_session", launch)
    result = await client.post(
        f"/api/coordinator/launch/{game_media.guid}", json={}, headers=user_headers
    )
    assert result.status_code == 403
    monkeypatch.setattr(
        api,
        "get_session_record",
        AsyncMock(
            return_value={
                "user_id": str(test_user.guid),
                "media_id": str(game_media.guid),
                "platform": "pc",
            }
        ),
    )
    result = await client.post(
        "/api/coordinator/reconnect",
        json={"session_id": "fa12ba1234abcd56"},
        headers=user_headers,
    )
    assert result.status_code == 403
    launch.assert_not_awaited()
    account = SimpleNamespace(
        permissions=p,
        db=db_session,
        user=test_user,
        visible=AsyncMock(return_value=game_media),
    )
    monkeypatch.setattr(games, "own_device", AsyncMock())
    send = AsyncMock()
    monkeypatch.setattr(games, "send", send)
    with pytest.raises(games.IntegrationError):
        await games.play_game(account, uuid4(), game_media.guid)
    send.assert_not_awaited()
