"""Connected apps use personal access. Normal sign-in credentials never leave Streamarr."""

import secrets
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlsplit

import pytest
from authlib.oauth2.rfc7636 import create_s256_code_challenge
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from sqlalchemy import select

from streamarr.core.config import settings
from streamarr.modules.integrations.models.grant import IntegrationGrant
from streamarr.modules.integrations.services.scopes import DEVICE_GRANT, HOME_ASSISTANT
from streamarr.modules.mcp.routes.mcp_server import mcp_lifespan
from streamarr.runtime.api import app

from .test_devices_api import (
    _command_origins,
    _create_device,
    _FakeRemoteControlManager,
)
from .test_media_api import _create_media_item

ROOT = "/api/integrations"
DEVICE = "/api/oauth/device"
TOKEN = "/api/oauth/token"
CALLBACK = "http://127.0.0.1:8102/callback"
BASE = "https://test"
ACTIVITY = ["catalog", "activity"]


@pytest.fixture(autouse=True)
def https(monkeypatch):
    monkeypatch.setattr(settings, "app_url", BASE)


def bearer(value):
    return {"Authorization": f"Bearer {value}"}


async def key(client, headers, *scopes):
    response = await client.post(
        ROOT + "/keys",
        json={"name": "Tablet", "scopes": ACTIVITY + list(scopes)},
        headers=headers,
    )
    assert response.status_code == 201
    return bearer(response.json()["token"])


async def start_device(client):
    result = await client.post(DEVICE, data={"client_id": HOME_ASSISTANT})
    assert result.status_code == 200 and result.headers["cache-control"] == "no-store"
    data = result.json()
    assert data["verification_uri"] == BASE + "/integrations/authorize"
    assert data["device_code"] not in data["verification_uri_complete"]
    assert data["user_code"] in data["verification_uri_complete"]
    return data["user_code"], {
        "client_id": HOME_ASSISTANT,
        "grant_type": DEVICE_GRANT,
        "device_code": data["device_code"],
    }


async def approve(client, headers, code, scopes, *, allow=True):
    return await client.post(
        ROOT + "/decision",
        headers=headers,
        json={"request": code, "scopes": scopes, "approve": allow},
    )


async def authorize(client, headers, *, scopes=ACTIVITY):
    code, args = await start_device(client)
    result = await approve(client, headers, code, scopes)
    assert result.status_code == 200
    exchanged = await client.post(TOKEN, data=args)
    assert exchanged.status_code == 200
    return exchanged.json()


async def test_device_confirmation_and_owner_revocation(
    client, user_headers, admin_headers, db_session
):
    code, args = await start_device(client)
    assert (await client.post(TOKEN, data=args)).json()[
        "error"
    ] == "authorization_pending"
    assert (await client.post(TOKEN, data=args)).json()["error"] == "slow_down"
    assert (
        await client.post(ROOT + "/consent", json={"request": code})
    ).status_code == 401
    consent = await client.post(
        ROOT + "/consent", headers=user_headers, json={"request": code}
    )
    assert consent.json()["user_code"] == code
    assert consent.json()["required"] == ACTIVITY
    assert args["device_code"] not in consent.text
    for invalid in [
        [],
        ["catalog"],
        ACTIVITY + ["game_end"],
        ACTIVITY + ["games"],
        ACTIVITY + ["admin"],
    ]:
        assert (await approve(client, user_headers, code, invalid)).status_code == 400
    assert (await approve(client, user_headers, code, ACTIVITY)).json()[
        "redirect_uri"
    ] is None
    assert (await approve(client, admin_headers, code, ACTIVITY)).status_code == 410
    tokens = (await client.post(TOKEN, data=args)).json()
    assert tokens["expires_in"] <= 900 and set(tokens["scope"].split()) == set(ACTIVITY)
    assert (await client.post(TOKEN, data=args)).json()["error"] == "expired_token"
    auth = bearer(tokens["access_token"])
    assert (await client.get("/api/devices/me", headers=auth)).status_code == 200
    assert (
        await client.get("/api/coordinator/sessions", headers=auth)
    ).status_code == 403
    assert (
        await client.post(
            "/api/devices/00000000-0000-0000-0000-000000000001/commands",
            headers=auth,
            json={},
        )
    ).status_code == 403
    assert (await client.post("/api/mcp", headers=auth)).status_code == 401
    assert (await client.get(ROOT + "/connections", headers=auth)).status_code == 401
    assert "email" in (await client.get("/api/auth/me", headers=admin_headers)).json()
    assert set((await client.get("/api/auth/me", headers=auth)).json()) == {
        "guid",
        "scopes",
    }
    result = await client.get(ROOT + "/connections", headers=user_headers)
    grant = result.json()["items"][0]
    assert grant["kind"] == "home_assistant" and grant["last_used_at"]
    stored = await db_session.scalar(select(IntegrationGrant))
    for value in [tokens["access_token"], tokens["refresh_token"]]:
        assert value not in result.text and value not in str(vars(stored))
    path = ROOT + "/connections/" + grant["guid"]
    assert (await client.delete(path, headers=admin_headers)).status_code == 404
    assert (await client.delete(path, headers=user_headers)).status_code == 204
    assert (await client.get("/api/auth/me", headers=auth)).status_code == 401
    assert (await client.get(ROOT + "/connections", headers=user_headers)).json()[
        "items"
    ] == []


async def test_device_denial_and_rotation_replay(client, user_headers):
    code, args = await start_device(client)
    await approve(client, user_headers, code, [], allow=False)
    assert (await client.post(TOKEN, data=args)).json()["error"] == "access_denied"
    old = await authorize(client, user_headers)
    params = {
        "grant_type": "refresh_token",
        "client_id": HOME_ASSISTANT,
        "refresh_token": old["refresh_token"],
    }
    for wrong in [
        {"client_id": "unrelated"},
        {"resource": BASE + "/api/mcp"},
        {"scope": "catalog activity control"},
        {"refresh_token": old["access_token"]},
    ]:
        assert (await client.post(TOKEN, data=params | wrong)).status_code == 400
    rotated = await client.post(TOKEN, data=params)
    assert rotated.status_code == 200
    new = rotated.json()
    assert old["refresh_token"] != new["refresh_token"]
    assert (
        await client.get("/api/auth/me", headers=bearer(old["access_token"]))
    ).status_code == 401
    auth = bearer(new["access_token"])
    assert (await client.get("/api/auth/me", headers=auth)).status_code == 200
    assert (await client.post(TOKEN, data=params)).json()["error"] == "invalid_grant"
    assert (await client.get("/api/auth/me", headers=auth)).status_code == 401


async def test_expiry_and_password_cutoff(client, user_headers, test_user, db_session):
    tokens = await authorize(client, user_headers)
    grant = await db_session.scalar(select(IntegrationGrant))
    grant.access_expires_at = datetime.now(UTC) - timedelta(seconds=1)
    await db_session.commit()
    assert (
        await client.get("/api/auth/me", headers=bearer(tokens["access_token"]))
    ).status_code == 401
    test_user.token_valid_after = datetime.now(UTC)
    await db_session.commit()
    expired = await client.post(
        TOKEN,
        data={
            "grant_type": "refresh_token",
            "client_id": HOME_ASSISTANT,
            "refresh_token": tokens["refresh_token"],
        },
    )
    assert expired.json()["error"] == "invalid_grant"


async def browser_request(client):
    redirect = await client.post(
        "/api/oauth/register",
        json={
            "client_name": "Pi Test",
            "redirect_uris": [CALLBACK],
            "token_endpoint_auth_method": "none",
        },
    )
    assert redirect.status_code == 201
    verifier = secrets.token_urlsafe(48)
    params = {
        "client_id": redirect.json()["client_id"],
        "resource": BASE + "/api/mcp",
        "scope": "catalog activity control",
        "redirect_uri": CALLBACK,
        "state": "opaque+state",
        "code_challenge": create_s256_code_challenge(verifier),
        "code_challenge_method": "S256",
        "response_type": "code",
    }
    return params, verifier


async def browser_code(client, headers):
    params, verifier = await browser_request(client)
    redirect = await client.get("/api/oauth/authorize", params=params)
    assert redirect.status_code == 303
    link = urlsplit(redirect.headers["location"])
    assert link.netloc == "test" and link.path == "/integrations/authorize"
    handle = parse_qs(link.query)["request"][0]
    assert (
        await approve(client, headers, handle, ACTIVITY + ["games"])
    ).status_code == 400
    accepted = await approve(client, headers, handle, ACTIVITY)
    callback = urlsplit(accepted.json()["redirect_uri"])
    result = parse_qs(callback.query)
    assert callback.netloc == "127.0.0.1:8102"
    assert result["iss"] == [BASE] and result["state"] == [params["state"]]
    return {
        "grant_type": "authorization_code",
        "code": result["code"][0],
        "client_id": params["client_id"],
        "code_verifier": verifier,
        "resource": params["resource"],
        "redirect_uri": CALLBACK,
    }


async def test_discovery_and_invalid_callbacks(client):
    challenge = await client.post("/api/mcp")
    assert challenge.status_code == 401
    path = "/.well-known/oauth-protected-resource/api/mcp"
    assert BASE + path in challenge.headers["www-authenticate"]
    assert (await client.get(path)).json()["authorization_servers"] == [BASE]
    meta = (await client.get("/.well-known/oauth-authorization-server")).json()
    assert meta["code_challenge_methods_supported"] == ["S256"]
    assert meta["issuer"] == BASE
    for uri in [
        "https://example.org/cb",
        "http://localhost:3333@elsewhere/cb",
        "http://127.0.0.1:1234/ok#x",
        "http://localhost:2222/cb?a=b",
        "http://localhost:80000/",
    ]:
        assert (
            await client.post("/api/oauth/register", json={"redirect_uris": [uri]})
        ).status_code == 400
    params, _ = await browser_request(client)
    for wrong in [
        {"redirect_uri": "http://127.0.0.1:8199/callback"},
        {"code_challenge_method": "plain"},
        {"response_type": "token"},
        {"resource": BASE + "/api"},
        {"scope": "admin"},
    ]:
        rejected = await client.get("/api/oauth/authorize", params=params | wrong)
        assert rejected.status_code == 400 and "location" not in rejected.headers


@pytest.mark.usefixtures("mcp_enabled")
async def test_mcp_authorization_code_flow(client, user_headers, db_session):
    params = await browser_code(client, user_headers)
    tokens = (await client.post(TOKEN, data=params)).json()
    assert "access_token" in tokens
    assert (await client.post(TOKEN, data=params)).json()["error"] == "invalid_grant"
    auth = bearer(tokens["access_token"])
    assert (await client.get("/api/auth/me", headers=auth)).status_code == 401
    async with mcp_lifespan(app):
        client.headers.update(auth)
        async with (
            streamable_http_client(BASE + "/api/mcp", http_client=client) as (
                read,
                write,
                _,
            ),
            ClientSession(read, write) as session,
        ):
            await session.initialize()
            tools = {t.name for t in (await session.list_tools()).tools}
            assert {"search_library", "my_devices", "active_playbacks"} <= tools
            assert not {"control_playback", "play_game", "send_game_text"} & tools
        client.headers.pop("Authorization", None)
    from streamarr.modules.settings.services.store import SettingsService

    await SettingsService(db_session).set("permissions.mcp_enabled", False)
    assert (await client.post("/api/mcp", headers=auth)).status_code == 403
    renewal = {
        "grant_type": "refresh_token",
        "client_id": params["client_id"],
        "refresh_token": tokens["refresh_token"],
    }
    assert (await client.post(TOKEN, data=renewal)).json()["error"] == "access_denied"
    revoke = {"token": tokens["refresh_token"], "client_id": params["client_id"]}
    assert (await client.post("/api/oauth/revoke", data=revoke)).status_code == 200
    assert (await client.post("/api/mcp", headers=auth)).status_code == 401


@pytest.mark.usefixtures("mcp_enabled")
async def test_pkce_or_audience_mismatch_does_not_issue_grant(client, user_headers):
    for wrong in [
        {"code_verifier": secrets.token_urlsafe(48)},
        {"client_id": "any"},
        {"redirect_uri": "http://localhost:8102/callback"},
        {"resource": BASE + "/api"},
    ]:
        params = await browser_code(client, user_headers)
        assert (await client.post(TOKEN, data=params | wrong)).status_code == 400
    assert not (await client.get(ROOT + "/connections", headers=user_headers)).json()[
        "items"
    ]


async def test_mcp_disabled_does_not_disable_ha(client, user_headers):
    params, _ = await browser_request(client)
    result = await client.get("/api/oauth/authorize", params=params)
    handle = parse_qs(urlsplit(result.headers["location"]).query)["request"][0]
    assert (await approve(client, user_headers, handle, ACTIVITY)).status_code == 403
    assert "access_token" in await authorize(client, user_headers)


async def test_game_start_and_end_are_separate_and_owned(
    client, admin_headers, test_superuser, db_session, monkeypatch
):
    from streamarr.infrastructure.messaging import websocket
    from streamarr.modules.gaming.services import session_control, session_updates
    from streamarr.modules.media.models.media import AvailabilityStatus, MediaType

    manager = _FakeRemoteControlManager()
    monkeypatch.setattr(websocket, "get_websocket_manager", lambda: manager)
    device = await _create_device(db_session, test_superuser, "game-client")
    game = await _create_media_item(
        db_session,
        title="Example",
        media_type=MediaType.GAMES,
        availability_status=AvailabilityStatus.AVAILABLE,
    )

    async def cards(owner, *, previews):
        assert owner == str(test_superuser.guid) and not previews
        return [
            {
                "session_id": "owned",
                "media_id": str(game.guid),
                "devices": 0,
                "preview": "excluded",
            }
        ], []

    monkeypatch.setattr(session_updates, "owned_sessions", cards)
    stop = AsyncMock()
    monkeypatch.setattr(session_control, "stop_game", stop)
    status = await key(client, admin_headers, "game_status")
    start = await key(client, admin_headers, "game_status", "game_start")
    end = await key(client, admin_headers, "game_status", "game_end")
    path = f"/api/devices/{device.guid}/commands"
    end_path = "/api/coordinator/sessions/stop"
    launch = {"command": "play_game", "payload": {"media_guid": str(game.guid)}}
    close = {"session_id": "owned", "confirmed": True}
    sessions = await client.get("/api/coordinator/sessions", headers=status)
    assert sessions.json()[0]["session_id"] == "owned"
    assert "excluded" not in sessions.text
    for auth in [status, end]:
        assert (await client.post(path, headers=auth, json=launch)).status_code == 403
    for auth in [status, start]:
        assert (
            await client.post(end_path, headers=auth, json=close)
        ).status_code == 403
    assert not manager.calls
    assert (await client.post(path, headers=start, json=launch)).status_code == 200
    assert manager.calls[-1]["payload"]["session_id"] == "owned"
    for change in [{"session_id": "foreign"}, {"confirmed": False}, {"confirmed": 1}]:
        assert (
            await client.post(end_path, headers=end, json=close | change)
        ).status_code in {400, 422}
    stop.assert_not_awaited()
    assert (await client.post(end_path, headers=end, json=close)).status_code == 200
    stop.assert_awaited_once()
    assert stop.await_args.args[0] == "owned" and stop.await_args.kwargs["end"] is True


async def test_personal_rest_limits_and_account_boundary(
    client, admin_headers, test_user, test_superuser, db_session, monkeypatch
):
    from streamarr.infrastructure.messaging import websocket

    manager = _FakeRemoteControlManager()
    monkeypatch.setattr(websocket, "get_websocket_manager", lambda: manager)
    personal = await _create_device(db_session, test_superuser, "home-player")
    sibling = await _create_device(db_session, test_user, "other-account-player")
    reader = await key(client, admin_headers)
    control = await key(client, admin_headers, "control")
    data = (await client.get("/api/devices/me", headers=control)).json()
    assert [row["guid"] for row in data["items"]] == [str(personal.guid)]
    assert "user_email" not in data["items"][0]
    assert "last_ip_address" not in data["items"][0]
    for path in ["/api/users/me/permissions", "/api/devices", ROOT + "/connections"]:
        assert (await client.get(path, headers=control)).status_code == 401
    assert (
        await client.post(ROOT + "/keys", json={"name": "Test"}, headers=control)
    ).status_code == 401
    denied = await client.post(
        f"/api/devices/{sibling.guid}/commands",
        headers=control,
        json={"command": "pause"},
    )
    assert denied.status_code == 404
    path = f"/api/devices/{personal.guid}/commands"
    assert (
        await client.post(path, headers=reader, json={"command": "pause"})
    ).status_code == 403
    for forbidden in ("play_game", "message", "park_game", "game_media"):
        assert (
            await client.post(path, headers=control, json={"command": forbidden})
        ).status_code == 403
    for extra in [
        {"command": "stop", "from_device_id": "spoof"},
        {"command": "stop", "owner": str(test_user.guid)},
        {"command": "pause", "payload": {"level": 2}},
    ]:
        assert (await client.post(path, headers=control, json=extra)).status_code == 422
    assert not manager.calls
    sent = await client.post(
        path, headers=control, json={"command": "seek", "payload": {"position": 84}}
    )
    assert sent.status_code == 200 and sent.json()["status"] == "sent"
    assert manager.calls[0]["payload"] == {"position": 84}
    assert manager.calls[0]["target_device_id"] == "home-player"
    assert await _command_origins(db_session, personal) == [{"channel": "integration"}]


async def test_events_only_on_meaningful_changes():
    from streamarr.modules.notifications.services.client_events import Changes

    observer = Changes(games=False)
    for event in ("device_command", "game_sessions_changed", "private_message"):
        await observer.receive({"event": event})
        assert not observer.wakeup.is_set()
    game_observer = Changes(games=True)
    await game_observer.receive({"event": "game_sessions_changed"})
    assert game_observer.wakeup.is_set()
    data = {
        "media_guid": "a",
        "device_id": "test",
        "position_seconds": 5,
        "is_playing": True,
    }
    for additions, expected in [
        ({}, True),
        ({"position_seconds": 6}, False),
        ({"position_seconds": 84}, True),
        ({"is_playing": False}, True),
        ({}, False),
        ({"volume": 0.27}, True),
        ({"queue_changed": True}, True),
        ({"queue_changed": False}, False),
        ({"media_guid": "b"}, True),
        ({"media_guid": None}, True),
    ]:
        data.update(additions)
        await observer.receive({"event": "device_playback", "data": data})
        assert observer.wakeup.is_set() is expected
        observer.wakeup.clear()
    await observer.receive({"event": "device_revoked"})
    assert observer.wakeup.is_set()


async def test_socket_is_receive_only_and_rechecks_revoked_grant(
    client, user_headers, test_user, db_session, monkeypatch
):
    import asyncio
    from contextlib import asynccontextmanager

    from starlette.websockets import WebSocket

    from streamarr.modules.notifications.routes.ws import (
        _socket_credential,
        websocket_endpoint,
    )
    from streamarr.modules.notifications.services import client_events as events

    @asynccontextmanager
    async def session():
        yield db_session

    channel = f"user:{test_user.guid}"
    service = AsyncMock()
    monkeypatch.setattr(events.sessionmanager, "session", session)
    monkeypatch.setattr(events, "get_redis_event_service", lambda: service)
    inbox = asyncio.Queue()
    outbox = asyncio.Queue()

    async def run(headers):
        encoded = [(k.lower().encode(), v.encode()) for k, v in headers.items()]
        scope = {"type": "websocket", "headers": encoded, "client": ("127.0.0.1", 1234)}
        await inbox.put({"type": "websocket.connect"})
        socket = WebSocket(scope, inbox.get, outbox.put)
        return asyncio.create_task(
            websocket_endpoint(socket, token=_socket_credential(socket))
        )

    async def recv():
        return await asyncio.wait_for(outbox.get(), 2)

    async def connect(auth):
        task = await run(auth)
        assert (await recv())["type"] == "websocket.accept"
        assert (await recv())["text"] == '{"event":"ready"}'
        assert service.subscribe.await_args.args[0] == channel
        return task

    invalid = await run(bearer("sai_invalid"))
    assert (await recv())["type"] == "websocket.close"
    await invalid
    service.subscribe.assert_not_awaited()
    # The unaccepted socket hasn't read the connect message.
    inbox.get_nowait()
    auth = await key(client, user_headers)
    reader = await connect(auth)
    await inbox.put({"type": "websocket.receive", "text": "stop"})
    assert (await recv())["code"] == 1008
    await reader
    task = await connect(auth)
    publish = service.subscribe.await_args.args[1]
    await publish({"event": "devices_changed", "data": {"title": "Private"}})
    assert (await recv())["text"] == '{"event":"changed"}'
    guid = (await client.get(ROOT + "/connections", headers=user_headers)).json()[
        "items"
    ][0]["guid"]
    assert (
        await client.delete(ROOT + "/connections/" + guid, headers=user_headers)
    ).status_code == 204
    await publish({"event": "devices_changed"})
    assert (await recv())["code"] == 4401
    await task
    assert service.unsubscribe.await_count == 2
    service.unsubscribe.assert_awaited_with(channel, publish)
