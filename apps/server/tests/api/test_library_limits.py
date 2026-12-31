"""Live limits exercise real policies against fake players. No physical devices."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy import select

from streamarr.modules.media.models.media import MediaType
from streamarr.modules.users.models.group import Group, UserGroupLink
from streamarr.modules.users.models.usage import LibraryUsage
from streamarr.modules.users.services import library_limits as limits
from streamarr.modules.users.services import library_sessions as live
from streamarr.modules.users.services.library_usage import record_usage
from streamarr.modules.users.services.permission import PermissionService

from .test_media_api import _create_media_item

MINUTE = {
    "time": {"budgets": [{"minutes": 1, "period": "rolling", "period_minutes": 120}]}
}


class Cursor(dict):
    async def get(self, name):
        return super().get(name)

    async def set(self, name, value, *, ex, nx=False):
        if nx and name in self:
            return False
        self[name] = value
        return True


@pytest.fixture
def players(monkeypatch):
    socket = SimpleNamespace(
        send_remote_control_command=AsyncMock(), broadcast_to_resource=AsyncMock()
    )
    monkeypatch.setattr(limits, "get_websocket_manager", lambda: socket)
    monkeypatch.setattr(limits.session_control, "stop_game", AsyncMock())
    monkeypatch.setattr(limits.coordinator, "request_companion_stop", AsyncMock())
    monkeypatch.setattr(limits.games, "revoke", AsyncMock())
    return socket


async def test_two_devices_one_budget_and_restart(
    db_session, test_user, test_user2, players
):
    owner = test_user.guid
    test_user.library_rules = {"movies": MINUTE}
    movie = await _create_media_item(db_session)
    track = await _create_media_item(db_session, media_type=MediaType.SONGS)
    assert await live.restricted_users(db_session) == {owner}
    now = datetime.now(UTC)
    cache = Cursor()
    devices = [
        live.Session(owner, movie.guid, "media:one", id, uuid4(), now.timestamp())
        for id in ("phone", "pc")
    ]
    audio = live.Session(owner, track.guid, "media:two", "radio", uuid4())
    await limits.enforce_account(db_session, cache, owner, devices, now)
    for step in (10, 20, 30):
        await limits.enforce_account(
            db_session, cache, owner, [*devices, audio], now + timedelta(seconds=step)
        )
    # A handoff and a sampler restart must not duplicate or refund a second.
    cache = Cursor()
    for step in (33, 43, 53, 60):
        await limits.enforce_account(
            db_session, cache, owner, [devices[1], audio], now + timedelta(seconds=step)
        )
    usage = (await db_session.scalars(select(LibraryUsage))).one()
    assert usage.ended_at - usage.started_at == timedelta(seconds=60)
    players.send_remote_control_command.assert_awaited_once_with(
        user_id=str(owner),
        target_device_id="pc",
        command="stop",
        payload={"expected_media_guid": str(movie.guid)},
        source_channel="library_limit",
    )
    assert players.broadcast_to_resource.await_args.args[-1] == {
        "library": "movies",
        "remaining_seconds": 0,
    }
    assert (
        await PermissionService(db_session).resolve_user_permissions(test_user2.guid)
    ).library_time == {}


async def test_does_not_count_paused_disconnected_stale_or_other_people(
    test_user, monkeypatch
):
    now = datetime.now(UTC)

    def device(**args):
        return SimpleNamespace(
            **(
                {
                    "device_id": "screen",
                    "guid": uuid4(),
                    "user_id": test_user.guid,
                    "current_media_guid": uuid4(),
                    "device_info": {},
                    "is_playing": True,
                    "playback_updated_at": now,
                }
                | args
            )
        )

    rows = [
        device(is_playing=False),
        device(playback_updated_at=now - timedelta(seconds=16)),
        device(user_id=uuid4()),
        device(device_id="valid"),
    ]
    monkeypatch.setattr(
        live, "current_players", AsyncMock(return_value=[(row, None) for row in rows])
    )
    observed = await live.active_media(None, {test_user.guid}, now)
    assert [row.device_id for row in observed] == ["valid"]


def test_coordinator_play_seconds_exclude_parked_gaps_and_jumps():
    now = datetime.now(UTC)
    previous = {"at": now.timestamp() - 10, "games": {"sid": 19}}

    def interval(seconds, parked=False):
        return limits.observed_interval(
            [
                live.Session(
                    uuid4(),
                    uuid4(),
                    "game:sid",
                    game="sid",
                    played=seconds,
                    parked=parked,
                )
            ],
            now,
            previous,
        )

    assert interval(40, True) is None
    assert interval(19) is None
    assert interval(21) == (now - timedelta(seconds=2), now)
    assert interval(1000) == (now - timedelta(seconds=10), now)
    previous["at"] -= 120
    assert interval(93) == (now - timedelta(seconds=limits.POLL), now)


async def test_group_usage_expires_and_guest_is_released_without_ending_the_host(
    db_session, test_user, test_user2, players
):
    now = datetime.now(UTC)
    owner = test_user.guid
    group = Group(
        name="Members",
        guid=uuid4(),
        allowed_libraries=["games"],
        max_game_streams=1,
        library_rules={"games": MINUTE},
    )
    db_session.add(group)
    await db_session.flush()
    db_session.add(UserGroupLink(user_id=owner, group_id=group.guid))
    game = await _create_media_item(db_session, media_type=MediaType.GAMES)
    assert owner in await live.restricted_users(db_session)
    await record_usage(db_session, owner, {"games": (now - timedelta(minutes=2), now)})
    await db_session.commit()
    room = uuid4()
    guest = live.Session(
        owner, game.guid, "guest:party", game="party", party=room, host=test_user2.guid
    )
    await limits.enforce_account(db_session, Cursor(), owner, [guest], now)
    limits.games.revoke.assert_awaited_once_with(room, test_user2.guid, "party", owner)
    limits.session_control.stop_game.assert_not_awaited()
    players.send_remote_control_command.assert_not_awaited()


async def test_stop_only_the_active_game_of_an_owner(db_session, test_user, players):
    now = datetime.now(UTC)
    test_user.library_rules = {"games": MINUTE}
    test_user.max_game_streams = 1
    game = await _create_media_item(db_session, media_type=MediaType.GAMES)
    await record_usage(
        db_session, test_user.guid, {"games": (now - timedelta(minutes=1), now)}
    )
    await db_session.commit()
    active = live.Session(test_user.guid, game.guid, "game:one", game="one", played=62)
    parked = live.Session(
        test_user.guid, game.guid, "game:two", game="two", parked=True, played=80
    )
    await limits.enforce_account(
        db_session, Cursor(), test_user.guid, [active, parked], now
    )
    players.send_remote_control_command.assert_not_awaited()
    limits.session_control.stop_game.assert_awaited_once_with(
        "one", db_session, test_user, end=True, expected_parked=False
    )


async def test_blocked_companion_does_not_stop_its_game(db_session, test_user, players):
    movie = await _create_media_item(db_session)
    test_user.library_rules = {"movies": {"block": [str(movie.guid)]}}
    session = live.Session(
        test_user.guid, movie.guid, "media:video", game="sid", companion="pip"
    )
    await limits.enforce_account(
        db_session, Cursor(), test_user.guid, [session], datetime.now(UTC)
    )
    players.send_remote_control_command.assert_not_awaited()
    limits.coordinator.request_companion_stop.assert_awaited_once_with(
        "sid", "pip", str(movie.guid)
    )
    limits.session_control.stop_game.assert_not_awaited()


@pytest.mark.parametrize(
    "change", ["account_hours", "account_libraries", "group_libraries"]
)
async def test_live_session_is_rechecked_when_only_library_or_login_access_changes(
    change, db_session, test_user, test_user2, players
):
    """No title or budget rule has to be present to recheck a running stream."""
    owner = test_user.guid
    movie = await _create_media_item(db_session)
    device = live.Session(owner, movie.guid, "media:one", "pc", uuid4())
    now = datetime.now(UTC)
    await limits.enforce_account(db_session, Cursor(), owner, [device], now)
    players.send_remote_control_command.assert_not_awaited()

    if change == "account_hours":
        days = (
            "monday",
            "tuesday",
            "wednesday",
            "thursday",
            "friday",
            "saturday",
            "sunday",
        )
        test_user.access_schedules = [
            {
                "day_of_week": days[(datetime.now().weekday() + 2) % 7],
                "start_hour": 0,
                "end_hour": 24,
            }
        ]
    elif change == "account_libraries":
        test_user.allowed_libraries = ["music"]
    else:
        group = Group(name="Music", guid=uuid4(), allowed_libraries=["music"])
        db_session.add(group)
        await db_session.flush()
        db_session.add(UserGroupLink(user_id=owner, group_id=group.guid))
    await db_session.commit()
    assert await live.restricted_users(db_session) == {owner}
    other = live.Session(test_user2.guid, movie.guid, "media:two", "phone", uuid4())
    await limits.enforce_account(db_session, Cursor(), other.user, [other], now)
    await limits.enforce_account(db_session, Cursor(), owner, [device], now)
    players.send_remote_control_command.assert_awaited_once_with(
        user_id=str(owner),
        target_device_id="pc",
        command="stop",
        payload={"expected_media_guid": str(movie.guid)},
        source_channel="library_limit",
    )


async def test_live_platform_change_keeps_permitted_game_and_other_players(
    db_session, test_user, test_user2, players
):
    """Check the selected ROM, even for two editions of the same game."""
    item = await _create_media_item(db_session, media_type=MediaType.GAMES)
    test_user.max_game_streams = 2
    test_user2.max_game_streams = 1
    now = datetime.now(UTC)
    owner = test_user.guid
    n64 = live.Session(owner, item.guid, "game:a", game="a", platform="n64")
    pc = live.Session(owner, item.guid, "game:b", game="b", platform="pc")
    other = live.Session(test_user2.guid, item.guid, "game:c", game="c", platform="pc")
    await db_session.commit()
    await limits.enforce_account(db_session, Cursor(), owner, [n64, pc], now)
    limits.session_control.stop_game.assert_not_awaited()

    test_user.library_rules = {"games": {"platforms": ["n64"]}}
    await db_session.commit()
    assert await live.restricted_users(db_session) == {owner}
    await limits.enforce_account(db_session, Cursor(), owner, [n64, pc], now)
    await limits.enforce_account(db_session, Cursor(), other.user, [other], now)
    limits.session_control.stop_game.assert_awaited_once_with(
        "b", db_session, test_user, end=True, expected_parked=False
    )
    players.send_remote_control_command.assert_not_awaited()
