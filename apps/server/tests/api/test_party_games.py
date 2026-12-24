"""Real group, library and token policies, with an in-memory game host."""

import json
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import httpx
import pytest
from jose import jwt
from sqlalchemy.dialects import postgresql

from streamarr.modules.gaming.routes import coordinator as api
from streamarr.modules.gaming.services import coordinator
from streamarr.modules.watchparty.services import games

SID = "1122334455667788"
KEY = "test-only-party-signing"


def claims(token):
    return jwt.decode(
        token, KEY, algorithms=["HS256"], audience=coordinator.COORDINATOR_JWT_AUDIENCE
    )


@pytest.fixture
async def host(test_superuser, game_media, monkeypatch):
    commands = []
    owner = str(test_superuser.guid)
    record = {"user_id": owner, "media_id": str(game_media.guid)}
    monkeypatch.setattr(coordinator, "COORDINATOR_JWT_SECRET", KEY)
    monkeypatch.setattr(
        coordinator, "get_session_record", AsyncMock(return_value=record)
    )
    monkeypatch.setattr(api, "get_session_record", coordinator.get_session_record)
    monkeypatch.setattr(
        api.runners, "proxy_origin", AsyncMock(return_value="http://runner.test")
    )
    monkeypatch.setattr(api, "game_ice", AsyncMock(return_value=[]))
    monkeypatch.setattr(
        api,
        "launch_session",
        AsyncMock(
            return_value={
                "session_id": SID,
                "ws_ticket": "test-host-ticket",
                "websocket_url": f"/api/coordinator-ws/{SID}",
            }
        ),
    )

    def command(request):
        token = claims(request.headers["Authorization"].removeprefix("Bearer "))
        assert token["sub"] == owner
        assert token["scope"] == f"coordinator:party:{SID}"
        assert request.url.path == f"/api/party/{SID}"
        command = json.loads(request.content)
        commands.append(command)
        if command["action"] == "players":
            players = {
                item["member"]: 2 for item in commands if item["action"] == "grant"
            }
            return httpx.Response(200, json={"controllers": 4, "players": players})
        if command["action"] == "grant":
            return httpx.Response(
                200, json={"controller": 2, "ticket_id": str(uuid4())}
            )
        return httpx.Response(200, json={"controllers": 4})

    async with httpx.AsyncClient(transport=httpx.MockTransport(command)) as runner:
        monkeypatch.setattr(
            games, "get_pinned_async_client", AsyncMock(return_value=runner)
        )
        yield commands


@pytest.fixture
async def room(client, admin_headers, game_media):
    response = await client.post(
        "/api/parties",
        headers=admin_headers,
        json={
            "media_id": str(game_media.guid),
            "media_type": "game",
            "allow_control": True,
        },
    )
    assert response.status_code == 201
    data = response.json()
    assert data["media_type"] == "game"
    assert not data["allow_control"] and data["game_session_id"] is None
    return data["guid"]


@pytest.fixture
async def shared(client, admin_headers, game_media, room, host):
    response = await client.post(
        f"/api/coordinator/launch/{game_media.guid}",
        headers=admin_headers,
        json={"party_id": room, "controllers": 1},
    )
    assert response.status_code == 200
    assert response.json()["party_shared"] is True
    assert api.launch_session.await_args.kwargs["controllers"] == 4
    assert host == [{"room": room, "action": "open"}]
    return room


async def join(client, headers, guid):
    result = await client.post(
        "/api/parties/join", headers=headers, json={"party_id": guid}
    )
    assert result.status_code == 200
    assert result.json()["game_session_id"] == SID


async def seat(client, headers, **options):
    return await client.post(
        "/api/coordinator/reconnect",
        headers=headers,
        json={"session_id": SID, **options},
    )


async def test_member_gets_a_controller_and_only_a_session_bound_guest_ticket(
    client, shared, user_headers, test_user, game_media, host
):
    options = {
        "mode": "join",
        "media_id": str(game_media.guid),
        "width": 1280,
        "height": 720,
    }
    assert (await seat(client, user_headers, **options)).status_code == 404
    listed = (await client.get("/api/parties", headers=user_headers)).json()["parties"]
    assert listed[0]["media_type"] == "game" and "game_session_id" not in listed[0]
    await join(client, user_headers, shared)
    assert (await seat(client, user_headers, mode="takeover")).status_code == 404
    assert (
        await seat(client, user_headers, mode="join", media_id=str(uuid4()))
    ).status_code == 404
    assert len(host) == 1
    response = await seat(client, user_headers, **options)
    assert response.status_code == 200
    data = response.json()
    assert data["controller"] == 2
    assert "fit_width" not in data["websocket_url"]
    assert host[-1] == {
        "room": shared,
        "action": "grant",
        "member": str(test_user.guid),
    }
    ticket = claims(data["ws_ticket"])
    assert ticket["scope"] == "coordinator:ws coordinator:guest"
    assert ticket["sid"] == SID and ticket["exp"] - ticket["iat"] <= 60
    assert ticket["sub"] != str(test_user.guid)
    for path, expected in [(SID, 204), (SID + "/preview", 403), ("f" * 16, 403)]:
        check = await client.get(
            "/api/coordinator/signal-target",
            headers={
                "X-Streamarr-Signal-Path": f"/api/coordinator-ws/{path}",
                "Authorization": "Bearer " + data["ws_ticket"],
            },
        )
        assert check.status_code == expected
    again = await seat(client, user_headers)
    assert claims(again.json()["ws_ticket"])["sub"] != ticket["sub"]
    assert (
        await client.post(f"/api/parties/{shared}/heartbeat", headers=user_headers)
    ).status_code == 204
    assert host[-1]["action"] == "renew"
    assert (
        await client.delete(f"/api/parties/{shared}/leave", headers=user_headers)
    ).status_code == 204
    assert host[-1] == {
        "room": shared,
        "action": "release",
        "member": str(test_user.guid),
    }
    assert (await seat(client, user_headers)).status_code == 404


async def test_ineligible_viewer_loses_access_even_if_already_joined(
    client, shared, user_headers, test_user, game_media, db_session, host
):
    await join(client, user_headers, shared)
    assert (await seat(client, user_headers)).status_code == 200
    test_user.parental_max_age = 12
    game_media.min_age = 16
    await db_session.commit()
    assert (await seat(client, user_headers)).status_code == 404
    assert (
        await client.post(f"/api/parties/{shared}/heartbeat", headers=user_headers)
    ).status_code == 404
    assert [entry["action"] for entry in host] == ["open", "grant", "release"]
    assert host[-1]["member"] == str(test_user.guid)


async def test_reconnect_locks_the_membership_changed_by_a_concurrent_kick(
    client,
    shared,
    user_headers,
    db_session,
    test_superuser,
    test_user,
    game_media,
    monkeypatch,
):
    # SQLite ignores FOR UPDATE. Verify the PostgreSQL query used for a real
    # grant. Locking only the room can read the connection state before a kick.
    await join(client, user_headers, shared)
    execute = AsyncMock(wraps=db_session.execute)
    monkeypatch.setattr(db_session, "execute", execute)
    record = {"user_id": str(test_superuser.guid), "media_id": str(game_media.guid)}
    node = Mock()
    result = await games.claim(db_session, SID, test_user.guid, record, node)
    assert result["controller"] == 2
    sql = str(execute.await_args.args[0].compile(dialect=postgresql.dialect()))
    assert "FOR UPDATE OF watch_party, watch_party_member" in sql


async def test_member_roster_shows_controllers_only_after_attachment(
    client, shared, user_headers, admin_headers, host, test_user, test_superuser
):
    path = f"/api/parties/{shared}"
    assert (await client.get(path, headers=user_headers)).status_code in (403, 404)
    assert len(host) == 1
    await join(client, user_headers, shared)
    view = (await client.get(path, headers=user_headers)).json()
    members = {m["user_id"]: m["controller"] for m in view["members"]}
    assert members == {str(test_superuser.guid): 1, str(test_user.guid): None}
    assert (await seat(client, user_headers)).status_code == 200
    view = (await client.get(path, headers=admin_headers)).json()
    assert host[-1] == {"room": shared, "action": "players"}
    assert {m["user_id"]: m["controller"] for m in view["members"]} == {
        str(test_superuser.guid): 1,
        str(test_user.guid): 2,
    }


async def test_share_wakes_waiting_members_but_sends_no_access_credentials(
    client, room, admin_headers, game_media, host, monkeypatch
):
    bus = AsyncMock()
    monkeypatch.setattr(games.events, "get_websocket_manager", lambda: bus)
    launched = await client.post(
        f"/api/coordinator/launch/{game_media.guid}",
        headers=admin_headers,
        json={"party_id": room},
    )
    assert launched.json()["party_shared"]
    assert host == [{"room": room, "action": "open"}]
    bus.broadcast_to_resource.assert_awaited_once()
    message = bus.broadcast_to_resource.await_args.kwargs
    assert message["event"] == "party_media_changed"
    assert message["resource_type"] == "party" and message["resource_id"] == room
    assert message["data"]["media_type"] == "game"
    assert set(message["data"]) == {
        "party_id",
        "media_id",
        "media_type",
        "media_title",
        "from_user_id",
    }


async def test_kick_and_end_close_peer_access_but_never_stop_host(
    client, shared, admin_headers, user_headers, test_user, host
):
    await join(client, user_headers, shared)
    assert (await seat(client, user_headers)).status_code == 200
    kicked = await client.delete(
        f"/api/parties/{shared}/members/{test_user.guid}", headers=admin_headers
    )
    assert kicked.status_code == 204
    assert host[-1]["action"] == "release"
    assert (await seat(client, user_headers)).status_code == 404
    assert (
        await client.delete(f"/api/parties/{shared}", headers=admin_headers)
    ).status_code == 204
    assert host[-1] == {"room": shared, "action": "close"}
    assert (await client.get("/api/parties", headers=user_headers)).json()[
        "parties"
    ] == []


async def test_no_implicit_sharing_or_room_hijacking(
    client, admin_headers, user_headers, room, game_media, host
):
    url = f"/api/coordinator/launch/{game_media.guid}"
    assert (
        await client.post(url, headers=user_headers, json={"party_id": room})
    ).status_code == 404
    api.launch_session.assert_not_called()
    solo = await client.post(url, headers=admin_headers, json={})
    assert solo.status_code == 200 and not solo.json()["party_shared"]
    assert host == []
    assert (await seat(client, user_headers)).status_code == 404


async def test_no_slot_never_issues_owner_token(
    client, shared, user_headers, host, monkeypatch
):
    from fastapi import HTTPException

    await join(client, user_headers, shared)
    monkeypatch.setattr(
        games,
        "_command",
        AsyncMock(side_effect=HTTPException(409, "No free player slot")),
    )
    denied = await seat(client, user_headers)
    assert denied.status_code == 409 and "ws_ticket" not in denied.json()
    assert len(host) == 1


async def test_session_cleanup_removes_party_from_directory(
    client, shared, admin_headers, db_session
):
    assert (await client.get(f"/api/parties/{shared}", headers=admin_headers)).json()[
        "game_session_id"
    ] == SID
    await games.game_finished(db_session, SID)
    assert (await client.get("/api/parties", headers=admin_headers)).json()[
        "parties"
    ] == []


async def test_unavailable_group_falls_back_to_private_stream(
    client, room, admin_headers, user_headers, game_media, monkeypatch, host
):
    from fastapi import HTTPException

    monkeypatch.setattr(
        games, "_command", AsyncMock(side_effect=HTTPException(409, "No controllers"))
    )
    launched = await client.post(
        f"/api/coordinator/launch/{game_media.guid}",
        headers=admin_headers,
        json={"party_id": room},
    )
    assert launched.status_code == 200 and launched.json()["party_shared"] is False
    assert (await client.get(f"/api/parties/{room}", headers=admin_headers)).json()[
        "game_session_id"
    ] is None
    assert (await seat(client, user_headers)).status_code == 404
    assert host == []


async def test_game_does_not_accept_media_sync_and_cannot_switch_while_live(
    client, shared, admin_headers
):
    path = f"/api/parties/{shared}"
    sync = await client.post(
        path + "/sync",
        headers=admin_headers,
        json={"current_time": 5, "is_playing": True},
    )
    assert sync.status_code in {400, 403, 404}
    update = await client.patch(
        path,
        headers=admin_headers,
        json={"media_id": str(uuid4()), "media_type": "movie"},
    )
    assert update.status_code in {400, 403, 404}
    assert (await client.get(path, headers=admin_headers)).json()[
        "media_type"
    ] == "game"
