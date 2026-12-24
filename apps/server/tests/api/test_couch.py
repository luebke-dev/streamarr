"""Authenticated two-device Couch Play against isolated Redis and real permissions."""

from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import HTTPException
from jose import jwt

from streamarr.modules.gaming.routes import coordinator as api
from streamarr.modules.gaming.services import coordinator, couch
from streamarr.modules.watchparty.services import games

PREFIX = "/api/coordinator/couch/"
SID = "aabbccdd00112233"
KEY = "test-only-couch"


@pytest.fixture(autouse=True)
def runner(test_superuser, game_media, monkeypatch):
    record = {"user_id": str(test_superuser.guid), "media_id": str(game_media.guid)}
    monkeypatch.setattr(coordinator, "COORDINATOR_JWT_SECRET", KEY)
    monkeypatch.setattr(
        coordinator, "get_session_record", AsyncMock(return_value=record)
    )
    monkeypatch.setattr(api, "game_ice", AsyncMock(return_value=[]))
    monkeypatch.setattr(couch, "game_ice", AsyncMock(return_value=[]))
    monkeypatch.setattr(api, "stop_game", AsyncMock())
    monkeypatch.setattr(
        api,
        "launch_session",
        AsyncMock(
            return_value={
                "session_id": SID,
                "ws_ticket": "owner-ticket",
                "websocket_url": "/api/coordinator-ws/" + SID,
            }
        ),
    )
    monkeypatch.setattr(
        games,
        "command",
        AsyncMock(return_value={"ticket_id": str(uuid4()), "controller": 1}),
    )
    return record


@pytest.fixture
async def offered(client, user_headers, game_media):
    response = await client.post(
        PREFIX + "create",
        headers=user_headers,
        json={"media_id": str(game_media.guid), "slot": 2},
    )
    assert response.status_code == 200
    assert response.headers["cache-control"] == "private, no-store"
    data = response.json()
    assert data.pop("expires_in") == 180
    return data


async def test_guest_profiles_are_distinct_and_not_combinable_with_party_or_launchers(
    client, admin_headers, game_media
):
    url = f"/api/coordinator/launch/{game_media.guid}"
    for extra in [{"party_id": str(uuid4())}, {"controllers": 2}]:
        assert (
            await client.post(
                url, headers=admin_headers, json={"couch": "guest", **extra}
            )
        ).status_code == 400
    assert (
        await client.post(url, headers=admin_headers, json={"couch": "invalid"})
    ).status_code == 422
    for kind in ("host", "guest", "guest"):
        assert (
            await client.post(url, headers=admin_headers, json={"couch": kind})
        ).status_code == 200
    calls = [x.kwargs for x in api.launch_session.await_args_list]
    assert all(x["fresh"] and x["controllers"] == 1 for x in calls)
    assert not calls[0]["app_id"].startswith("guest:")
    assert calls[1]["app_id"].startswith("guest:")
    assert len({x["app_id"] for x in calls}) == 3


async def test_one_consent_for_one_screen_and_title(
    client, offered, admin_headers, user_headers, test_user, test_superuser, game_media
):
    async def screen(action, headers=user_headers):
        return await client.post(
            PREFIX + "display", headers=headers, json={**offered, "action": action}
        )

    lookup = {"code": offered["code"]}
    assert (await screen("ticket")).json() == {"status": "pending"}
    assert (
        await client.post(PREFIX + "preview", headers=user_headers, json=lookup)
    ).status_code == 404
    info = (
        await client.post(PREFIX + "preview", headers=admin_headers, json=lookup)
    ).json()
    assert info == {
        "title": game_media.title,
        "slot": 2,
        "screen": test_user.first_name,
        "room": offered["room"],
    }
    assert (
        await client.post(
            PREFIX + "approve",
            headers=admin_headers,
            json={**offered, "room": str(uuid4())},
        )
    ).status_code == 404
    api.launch_session.assert_not_awaited()
    response = await client.post(
        PREFIX + "approve", headers=admin_headers, json=offered
    )
    assert response.json() == {"status": "approved"}
    assert (
        await client.post(PREFIX + "approve", headers=admin_headers, json=offered)
    ).status_code == 404
    api.launch_session.assert_awaited_once()
    assert api.launch_session.await_args.kwargs["user_id"] == str(test_superuser.guid)
    assert api.launch_session.await_args.kwargs["fresh"]
    assert games.command.await_args.args[3:] == ("lend", test_user.guid)
    assert (await screen("ticket", admin_headers)).status_code == 404
    assert (await screen("poll")).json() == {"status": "ready"}
    data = (await screen("ticket")).json()
    assert data["session_id"] == SID and data["controller"] == 1
    assert data["websocket_url"].endswith(SID)
    claims = jwt.decode(
        data["ws_ticket"],
        KEY,
        algorithms=["HS256"],
        audience=coordinator.COORDINATOR_JWT_AUDIENCE,
    )
    assert (
        claims["sid"] == SID and claims["scope"] == "coordinator:ws coordinator:guest"
    )
    assert claims["sub"] not in (str(test_superuser.guid), str(test_user.guid))
    assert (await screen("heartbeat")).json() == {"status": "connected"}
    assert (await screen("close")).json() == {"status": "closed"}
    assert games.command.await_args.args[3] == "close"
    assert (await screen("ticket")).status_code == 404
    api.stop_game.assert_not_awaited()


async def test_recheck_display_age_on_renewal(
    client, offered, user_headers, admin_headers, game_media, db_session, test_user
):
    assert (
        await client.post(PREFIX + "approve", headers=admin_headers, json=offered)
    ).status_code == 200
    test_user.parental_max_age = 10
    game_media.min_age = 16
    await db_session.commit()
    assert (
        await client.post(
            PREFIX + "display",
            headers=user_headers,
            json={**offered, "action": "heartbeat"},
        )
    ).status_code == 404
    assert games.command.await_args.args[3] == "close"


async def test_expired_screen_and_changed_session_fail_closed(
    client, offered, user_headers, admin_headers, runner
):
    assert (
        await client.post(PREFIX + "approve", headers=admin_headers, json=offered)
    ).status_code == 200
    runner["media_id"] = str(uuid4())
    assert (
        await client.post(
            PREFIX + "display",
            headers=user_headers,
            json={**offered, "action": "ticket"},
        )
    ).status_code == 404
    assert games.command.await_args.args[3] == "close"
    assert (
        await client.post(PREFIX + "approve", headers=admin_headers, json=offered)
    ).status_code == 404


async def test_expiry_blocks_approval(client, offered, admin_headers):
    redis = await couch.get_redis()
    await redis.expire(couch._key(offered["code"]), 0)
    assert (
        await client.post(PREFIX + "approve", headers=admin_headers, json=offered)
    ).status_code == 404
    api.launch_session.assert_not_awaited()


async def test_cancel_during_launch_rolls_back_only_fresh_game(
    client, offered, admin_headers, test_user, test_superuser
):
    async def start(**_kwargs):
        await couch.display(
            None,
            couch.Display(**offered, action="close"),
            test_user,
            None,
            via_link=False,
        )
        return {"session_id": SID}

    api.launch_session.side_effect = start
    assert (
        await client.post(PREFIX + "approve", headers=admin_headers, json=offered)
    ).status_code == 404
    assert api.stop_game.await_args.args[0] == SID
    assert api.stop_game.await_args.args[2].guid == test_superuser.guid
    assert api.stop_game.await_args.kwargs["end"]
    assert games.command.await_args.args[3] == "close"


async def test_a_busy_player_profile_is_never_replaced(client, offered, admin_headers):
    api.launch_session.side_effect = coordinator.ProfileInUse()
    assert (
        await client.post(PREFIX + "approve", headers=admin_headers, json=offered)
    ).status_code == 423
    api.stop_game.assert_not_awaited()
    games.command.assert_not_awaited()


async def test_only_one_device_can_reserve(
    offered, db_session, test_superuser, monkeypatch
):
    from streamarr.modules.users.services.permission import PermissionService

    perms = await PermissionService(db_session).resolve_user_permissions(
        test_superuser.guid
    )
    pending = await couch._read(couch.Pairing(**offered))
    monkeypatch.setattr(couch, "_read", AsyncMock(return_value=pending))
    await couch.reserve(db_session, couch.Pairing(**offered), test_superuser, perms)
    with pytest.raises(HTTPException) as exc:
        await couch.reserve(db_session, couch.Pairing(**offered), test_superuser, perms)
    assert exc.value.status_code == 404
