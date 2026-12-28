"""Authenticated two-device Couch Play against isolated Redis and real permissions."""

import json
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from fastapi import HTTPException
from jose import jwt

from streamarr.modules.computing.services import credentials
from streamarr.modules.gaming.routes import coordinator as api
from streamarr.modules.gaming.services import coordinator, couch
from streamarr.modules.watchparty.services import games

PREFIX = "/api/coordinator/couch/"
SID = "aabbccdd00112233"
KEY = "test-only-couch"


@pytest.fixture(autouse=True)
def runner(test_superuser, game_media, monkeypatch):
    record = {"user_id": str(test_superuser.guid), "media_id": str(game_media.guid)}
    monkeypatch.setattr(credentials, "COORDINATOR_JWT_SECRET", KEY)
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
    assert all(x["fresh"] and x["couch"] and x["controllers"] == 1 for x in calls)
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
        audience=credentials.COORDINATOR_JWT_AUDIENCE,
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


async def test_local_pads_are_explicit_and_never_terminate_a_personal_game(
    client, admin_headers, game_media
):
    for count in (1, 2, 4):
        result = await client.post(
            f"/api/coordinator/launch/{game_media.guid}",
            headers=admin_headers,
            json={"controllers": count},
        )
        assert result.status_code == 200
        args = api.launch_session.await_args.kwargs
        assert args["couch"] is (count > 1)
        assert args["fresh"] is (count > 1)


async def test_only_host_can_assign_a_phone_and_no_ticket_has_playback_rights(
    client, admin_headers, user_headers, runner, monkeypatch
):
    route = PREFIX + "controller"
    invitation = {"action": "open", "session_id": SID}
    lobby = str(uuid4())
    token_id = str(uuid4())
    request_id = str(uuid4())
    approve = {
        "action": "approve",
        "session_id": SID,
        "source_id": SID,
        "lobby_id": lobby,
        "request_id": request_id,
        "seat": 3,
        "player": 3,
    }
    commands = []

    def command(request):
        token = jwt.decode(
            request.headers["Authorization"].removeprefix("Bearer "),
            KEY,
            algorithms=["HS256"],
            audience=credentials.COORDINATOR_JWT_AUDIENCE,
        )
        assert token["scope"] == f"coordinator:controller:{SID}"
        assert token["sub"] == runner["user_id"]
        assert request.url.path == f"/api/controller/{SID}"
        body = json.loads(request.content)
        commands.append(body)
        if body["action"] == "open":
            return httpx.Response(200, json={"lobby_id": lobby, "expires_in": 300})
        if body["action"] == "invite":
            return httpx.Response(200, json={"ticket_id": token_id, "expires_in": 20})
        assert body["action"] == "answer"
        return httpx.Response(200, json={})

    monkeypatch.setattr(api, "get_session_record", coordinator.get_session_record)
    monkeypatch.setattr(
        api.runners, "proxy_origin", AsyncMock(return_value="http://runner.test")
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(command)) as host:
        monkeypatch.setattr(
            coordinator, "get_pinned_async_client", AsyncMock(return_value=host)
        )
        for payload in [invitation, approve]:
            assert (await client.post(route, json=payload)).status_code in (401, 403)
            assert (
                await client.post(route, headers=user_headers, json=payload)
            ).status_code == 404
        for changes in (
            {"player": 0},
            {"seat": 5},
            {"session_id": "other"},
            {"action": "invite"},
            {"source_id": None},
            {"lobby_id": None},
            {"request_id": None},
            {"player": True},
            {"ticket_id": str(uuid4())},
            {"display": {"room": str(uuid4()), "code": "ABCDEFGH"}},
        ):
            assert (
                await client.post(
                    route, headers=admin_headers, json={**approve, **changes}
                )
            ).status_code == 422
        assert commands == []
        response = await client.post(route, headers=admin_headers, json=invitation)
        assert response.status_code == 200 and commands == [{"action": "open"}]
        assert response.headers["cache-control"] == "private, no-store"
        data = response.json()
        assert data["session_id"] == SID and data["expires_in"] == 300
        assert data["lobby_id"] == lobby
        denied = await client.post(
            route,
            headers=admin_headers,
            json={
                "action": "deny",
                "session_id": SID,
                "lobby_id": lobby,
                "request_id": str(uuid4()),
            },
        )
        assert denied.json() == {} and commands[-1]["approval"] is None
        accepted = await client.post(route, headers=admin_headers, json=approve)
        assert accepted.json() == {} and len(commands) == 4
        assert commands[2] == {"action": "invite", "player": 3}
        answer = commands[-1]
        assert answer["request_id"] == request_id and answer["lobby_id"] == lobby
        assert (
            answer["approval"]["seat"] == 3 and answer["approval"]["session_id"] == SID
        )
    for token, scope, nonce, limit in [
        (data["ticket"], couch.ASK_SCOPE, lobby, 300),
        (answer["approval"]["ticket"], couch.PAD_SCOPE, token_id, 60),
    ]:
        claims = jwt.decode(
            token,
            KEY,
            algorithms=["HS256"],
            audience=credentials.COORDINATOR_JWT_AUDIENCE,
        )
        assert claims["sid"] == "pad:" + SID and claims["scope"] == scope
        assert claims["sub"] == nonce and runner["user_id"] not in str(claims)
        assert claims["exp"] - claims["iat"] == limit
        for path, expected in [
            (SID + "/pad", 204),
            (SID, 403),
            (SID + "/preview", 403),
            ("f" * 16 + "/pad", 403),
        ]:
            check = await client.get(
                "/api/coordinator/signal-target",
                headers={
                    "X-Streamarr-Signal-Path": f"/api/coordinator-ws/{path}",
                    "Sec-WebSocket-Protocol": "coordinator, " + token,
                },
            )
            assert check.status_code == expected


async def test_abandoned_request_releases_its_own_reservation_only(
    client, admin_headers, runner, monkeypatch
):
    ticket_id = str(uuid4())
    command = AsyncMock(side_effect=[{"ticket_id": ticket_id}, HTTPException(404), {}])
    monkeypatch.setattr(coordinator, "session_command", command)
    response = await client.post(
        PREFIX + "controller",
        headers=admin_headers,
        json={
            "action": "approve",
            "player": 1,
            "seat": 3,
            "session_id": SID,
            "source_id": "e" * 16,
            "request_id": str(uuid4()),
            "lobby_id": str(uuid4()),
        },
    )
    assert response.status_code == 404
    assert command.await_args_list[1].args[1] == "e" * 16
    command.assert_awaited_with(
        runner["user_id"],
        SID,
        "controller",
        {"action": "cancel", "ticket_id": ticket_id},
    )


async def test_paired_screen_requires_approval_and_rechecks_ownership(
    client, admin_headers, user_headers, offered, runner, monkeypatch
):
    command = AsyncMock(
        return_value={
            "controllers": 1,
            "connected": [],
            "pending": [{"name": "Private"}],
            "lobby_id": str(uuid4()),
        }
    )
    monkeypatch.setattr(coordinator, "session_command", command)

    async def status(headers=user_headers, **extra):
        return await client.post(
            PREFIX + "controller",
            headers=headers,
            json={"display": offered, "action": "status", **extra},
        )

    assert (await status()).status_code == 404
    assert (
        await client.post(PREFIX + "approve", headers=admin_headers, json=offered)
    ).status_code == 200
    assert (await status(admin_headers)).status_code == 404
    assert (await status(session_id=SID)).status_code == 422
    assert (await status(action="open")).status_code == 422
    assert (await status(action="disconnect", player=2)).status_code == 422
    command.assert_not_awaited()
    assert (await status()).json() == {"controllers": 1, "connected": []}
    command.assert_awaited_once_with(
        runner["user_id"], SID, "controller", {"action": "status"}
    )
    runner["user_id"] = str(uuid4())
    assert (await status()).status_code == 404
    command.assert_awaited_once()


@pytest.mark.parametrize("right", ["party_join", "party_control", "party_create"])
async def test_couch_and_qr_cannot_bypass_party_policy(
    client, user_headers, db_session, test_user, game_media, monkeypatch, right
):
    setattr(test_user, right, False)
    await db_session.commit()
    command = AsyncMock()
    monkeypatch.setattr(coordinator, "session_command", command)
    url = f"/api/coordinator/launch/{game_media.guid}"
    for data in (
        {"couch": "guest"},
        {"controllers": 2},
        {"couch": "host", "invited": True},
    ):
        assert (
            await client.post(url, headers=user_headers, json=data)
        ).status_code == 403
    assert (
        await client.post(
            PREFIX + "create",
            headers=user_headers,
            json={"media_id": str(game_media.guid), "slot": 2},
        )
    ).status_code == 403
    assert (
        await client.post(
            PREFIX + "controller",
            headers=user_headers,
            json={"action": "open", "session_id": SID},
        )
    ).status_code == 403
    api.launch_session.assert_not_awaited()
    command.assert_not_awaited()


async def test_couch_locks_its_platform_for_both_screen_and_owner(
    client, admin_headers, user_headers, test_user, db_session, offered, runner
):
    test_user.library_rules = {"games": {"platforms": ["snes"]}}
    await db_session.commit()
    response = await client.post(
        PREFIX + "approve", headers=admin_headers, json=offered
    )
    assert response.status_code == 404
    api.launch_session.assert_not_awaited()
    test_user.library_rules = {"games": {"platforms": ["pc"]}}
    await db_session.commit()
    assert (
        await client.post(PREFIX + "approve", headers=admin_headers, json=offered)
    ).status_code == 200
    runner["platform"] = "snes"
    response = await client.post(
        PREFIX + "display", headers=user_headers, json={**offered, "action": "ticket"}
    )
    assert response.status_code == 404
