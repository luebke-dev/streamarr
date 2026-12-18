import asyncio
from unittest.mock import patch
from uuid import uuid4

import httpx
import pytest

from streamarr.services import game_push as push
from streamarr.services.rate_limiter import get_redis

PATH = "/api/lightrays/sessions/push"


@pytest.mark.asyncio
async def test_device_only_reads_own_cards_and_can_be_revoked(
    client, user_headers, test_user
):
    device = {"device": str(uuid4())}
    response = await client.post(PATH, headers=user_headers, json=device)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    auth = {"Authorization": "Push " + response.json()["token"]}
    with patch(
        "streamarr.api.v1.game_push.owned_sessions",
        return_value=([{"title": "Play"}], []),
    ) as owned:
        cards = await client.get(PATH, headers=auth)
        assert cards.status_code == 200, cards.text
        assert cards.json()[0]["title"] == "Play"
        owned.assert_awaited_once_with(str(test_user.guid), previews=True)
    assert (await client.get(PATH)).status_code == 401
    assert (await client.get(PATH, headers=user_headers)).status_code == 401
    renewed = await client.post(PATH, headers=user_headers, json=device)
    assert (await client.get(PATH, headers=auth)).status_code == 401
    assert (await client.delete(PATH, headers=auth)).status_code == 204
    new = {"Authorization": "Push " + renewed.json()["token"]}
    assert (await client.delete(PATH, headers=new)).status_code == 204
    assert (await client.get(PATH, headers=new)).status_code == 401


@pytest.mark.asyncio
async def test_firebase_default_without_link(client, user_headers, monkeypatch):
    monkeypatch.delenv("STREAMARR_PUSH_BRIDGE_URL", raising=False)
    assert push.bridge_url() == "https://api.streamarr.luebke.dev/push"
    response = await client.post(
        PATH,
        headers=user_headers,
        json={"device": str(uuid4()), "firebase": "abc" * 30},
    )
    assert response.status_code == 200


@pytest.mark.asyncio
async def test_firebase_off_without_bridge(client, user_headers, monkeypatch):
    monkeypatch.setenv("STREAMARR_PUSH_BRIDGE_URL", "")
    response = await client.post(
        PATH,
        headers=user_headers,
        json={"device": str(uuid4()), "firebase": "abc" * 30},
    )
    assert response.status_code == 503


@pytest.mark.asyncio
async def test_state_changes_only_wake_owners(monkeypatch):
    owner = str(uuid4())
    redis = await get_redis()
    monkeypatch.setenv("STREAMARR_PUSH_BRIDGE_URL", "https://bridge.example")
    clear = "firebase-test-token-" * 8
    token = await push.register(owner, str(uuid4()), clear)
    assert clear not in await redis.get(push.credential_key(token))
    await redis.zadd(push._user_set_key(owner), {"game": 1})
    row = {
        "session_id": "game",
        "title": "Private title",
        "input_idle_seconds": 1,
        "devices": 1,
    }
    policy = push.InactivitySettings(enabled=True, minutes=10)
    with (
        patch.object(push, "owned_sessions", return_value=([row], [])) as sessions,
        patch.object(
            httpx.AsyncClient, "post", return_value=httpx.Response(204)
        ) as send,
    ):
        await push.sync_registered(policy)
        send.assert_awaited_once_with(
            "https://bridge.example/v1/wake", json={"token": clear}
        )
        row["input_idle_seconds"] = 599
        await push.sync_owner(owner, policy)
        assert send.await_count == 1
        row["input_idle_seconds"] = 600
        await push.sync_owner(owner, policy)
        assert send.await_count == 2
        row["devices"] = 2
        await push.sync_owner(owner, policy)
        assert send.await_count == 3
        sessions.return_value = ([], [])
        await redis.delete(push._user_set_key(owner))
        await push.sync_owner(owner, policy)
        await push.sync_owner(owner, policy)
        assert send.await_count == 4


@pytest.mark.asyncio
async def test_bridge_has_fixed_payload_and_no_arbitrary_destinations():
    from unittest.mock import AsyncMock

    from streamarr.push_bridge import Firebase, app

    token = "A" * 100
    app.state.store = await get_redis()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://test"
    ) as client:
        with patch.object(
            Firebase, "authorize", new_callable=AsyncMock, return_value="oauth"
        ):
            outbound = AsyncMock()
            app.state.firebase = Firebase({"project_id": "test"}, outbound)
            outbound.post.return_value = httpx.Response(200)
            assert (
                await client.post("/v1/wake", json={"token": token})
            ).status_code == 204
            url = outbound.post.call_args.args[0]
            assert url == "https://fcm.googleapis.com/v1/projects/test/messages:send"
            message = outbound.post.call_args.kwargs["json"]["message"]
            assert message["data"] == {"event": "game_sessions"}
            assert message["token"] == token
            assert "notification" not in message
            bad = await client.post("/v1/wake", json={"token": token, "title": "spam"})
            assert bad.status_code == 422 and token not in bad.text
            outbound.post.return_value = httpx.Response(
                404, json={"error": {"details": [{"errorCode": "UNREGISTERED"}]}}
            )
            assert (
                await client.post("/v1/wake", json={"token": token})
            ).status_code == 410
            for _ in range(10):
                await client.post("/v1/wake", json={"token": token})
            assert (
                await client.post("/v1/wake", json={"token": token})
            ).status_code == 429


@pytest.mark.asyncio
async def test_live_socket_uses_redis_owner_channel(
    client, user_headers, test_user, test_db_engine
):
    import asyncio
    import socket
    from contextlib import asynccontextmanager

    import uvicorn
    import websockets
    from fastapi import FastAPI
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from streamarr.api.v1 import game_push

    @asynccontextmanager
    async def session():
        async with async_sessionmaker(test_db_engine)() as db:
            yield db

    app = FastAPI()
    app.include_router(game_push.router, prefix="/api/lightrays")
    redis = await get_redis()
    response = await client.post(
        PATH, headers=user_headers, json={"device": str(uuid4())}
    )
    headers = {"Authorization": "Push " + response.json()["token"]}
    owner = str(test_user.guid)
    with (
        socket.socket() as sock,
        patch.object(game_push.sessionmanager, "session", session),
    ):
        sock.bind(("127.0.0.1", 0))
        url = f"ws://127.0.0.1:{sock.getsockname()[1]}{PATH}/ws"
        server = uvicorn.Server(
            uvicorn.Config(
                app, lifespan="off", log_level="error", ws="websockets-sansio"
            )
        )
        task = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            async with asyncio.timeout(7):
                while not server.started:
                    await asyncio.sleep(0.01)
                async with websockets.connect(
                    url, additional_headers=headers, proxy=None
                ) as ws:
                    assert await ws.recv() == "sync"
                    assert await redis.publish(push.channel("another"), "sync") == 0
                    assert await redis.publish(push.channel(owner), "sync") == 1
                    while (event := await ws.recv()) == "ping":
                        pass
                    assert event == "sync"
                    await client.delete(PATH, headers=headers)
                    await redis.publish(push.channel(owner), "sync")
                    await ws.wait_closed()
                    assert ws.close_code == 4001
        finally:
            server.should_exit = True
            await task


@pytest.mark.asyncio
async def test_bridge_signs_google_request_once_for_parallel_deliveries():
    import asyncio
    from urllib.parse import parse_qs

    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from jose import jwt

    from streamarr.push_bridge import GOOGLE_TOKEN, SCOPE, Firebase

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    account = {
        "client_email": "push@example.test",
        "project_id": "streamarr-test",
        "private_key": key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ).decode(),
    }
    public = key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    grants = []

    def send(request):
        if str(request.url) == GOOGLE_TOKEN:
            assertion = parse_qs(request.content.decode())["assertion"][0]
            claims = jwt.decode(
                assertion, public, audience=GOOGLE_TOKEN, algorithms=["RS256"]
            )
            assert claims["scope"] == SCOPE
            assert claims["iss"] == account["client_email"]
            grants.append(claims)
            return httpx.Response(
                200, json={"access_token": "mock", "expires_in": 3600}
            )
        assert request.headers["authorization"] == "Bearer mock"
        return httpx.Response(200)

    async with httpx.AsyncClient(transport=httpx.MockTransport(send)) as client:
        firebase = Firebase(account, client)
        assert await asyncio.gather(
            firebase.send("device1"), firebase.send("device2")
        ) == [204, 204]
    assert len(grants) == 1


@pytest.mark.asyncio
async def test_failed_end_wake_retries_without_active_sessions(monkeypatch):
    owner = str(uuid4())
    monkeypatch.setenv("STREAMARR_PUSH_BRIDGE_URL", "https://bridge.example/push")
    await push.register(owner, str(uuid4()), "device" * 10)
    policy = push.InactivitySettings()
    with (
        patch.object(push, "owned_sessions", return_value=([], [])),
        patch.object(
            httpx.AsyncClient,
            "post",
            side_effect=[httpx.Response(503), httpx.Response(204)],
        ) as send,
    ):
        await push.sync_owner(owner, policy, explicit=True)
        await push.sync_registered(policy)
        await push.sync_registered(policy)
        assert send.await_count == 2


@pytest.mark.asyncio
async def test_capability_honours_global_logout(client, user_headers, test_user):
    from streamarr.auth.token_revocation import revoke_user_refresh_tokens

    response = await client.post(
        PATH, headers=user_headers, json={"device": str(uuid4())}
    )
    headers = {"Authorization": "Push " + response.json()["token"]}
    second = await push.register(str(test_user.guid), str(uuid4()), "firebase" * 10)
    other = await push.register(str(uuid4()), str(uuid4()), None)
    await revoke_user_refresh_tokens(test_user.guid)
    assert await push.resolve(second) is None
    assert await push.resolve(other) is not None
    assert await (await get_redis()).zscore(push.OWNERS, str(test_user.guid)) is None
    assert (await client.get(PATH, headers=headers)).status_code == 401


@pytest.mark.asyncio
async def test_password_reset_revokes_push_registration(
    client, user_headers, test_user
):
    from streamarr.auth.jwt_handler import jwt_handler

    response = await client.post(
        PATH, headers=user_headers, json={"device": str(uuid4())}
    )
    device = response.json()["token"]
    token = jwt_handler.create_password_reset_token(
        user_id=str(test_user.guid),
        email=test_user.email,
        password_hash=test_user.hashed_password,
    )
    result = await client.post(
        "/api/auth/reset-password",
        json={"token": token, "password": "ReplacementOnlyForTest123!"},
    )
    assert result.status_code == 200
    assert await push.resolve(device) is None


@pytest.mark.asyncio
async def test_free_daily_limit_is_atomic_and_resets_at_midnight(monkeypatch):
    import asyncio
    import hashlib
    from unittest.mock import AsyncMock

    from streamarr import push_bridge as bridge

    token = "test-token" * 10
    key = "daily:123:" + hashlib.sha256(token.encode()).hexdigest()
    store = await get_redis()
    bridge.app.state.store = store
    bridge.app.state.firebase = AsyncMock()
    send = bridge.app.state.firebase.send
    monkeypatch.setattr(bridge, "_utc_window", lambda: (123, 42))
    await store.set(key, 499, ex=102)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=bridge.app), base_url="https://test"
    ) as client:

        async def submit(target=token):
            return await client.post("/push/v1/wake", json={"token": target})

        send.return_value = 503
        assert (await submit()).status_code == 503
        assert await store.get(key) == "499"
        send.return_value = 204
        responses = await asyncio.gather(submit(), submit())
        assert sorted(r.status_code for r in responses) == [204, 429]
        assert (
            next(r for r in responses if r.status_code == 429).headers["Retry-After"]
            == "42"
        )
        assert await store.get(key) == "500"
        assert send.await_count == 2
        assert (await submit("different-device" * 6)).status_code == 204
        monkeypatch.setattr(bridge, "_utc_window", lambda: (124, 86400))
        assert (await submit()).status_code == 204


@pytest.mark.asyncio
async def test_idle_inbox_deduplicates_wake_retries_and_resets_after_input():
    redis = await get_redis()
    owner = str(uuid4())
    row = {
        "session_id": "test",
        "title": "Game",
        "media_id": str(uuid4()),
        "input_idle_seconds": 601,
    }
    policy = push.InactivitySettings(enabled=True, minutes=10)
    with (
        patch("streamarr.database.sessionmanager.session") as session,
        patch("streamarr.services.notification.NotificationService.create") as create,
    ):
        from unittest.mock import AsyncMock

        session.return_value = AsyncMock()
        await push._record_idle(owner, [row], policy, redis)
        await push._record_idle(owner, [row], policy, redis)
        assert create.await_count == 1
        assert str(create.await_args.args[0].user_id) == owner
        await push._record_idle(owner, [dict(row, input_idle_seconds=0)], policy, redis)
        await push._record_idle(owner, [row], policy, redis)
        assert create.await_count == 2


@pytest.mark.asyncio
async def test_media_only_scope_and_transitions(client, user_headers, test_user):
    device = {
        "device": str(uuid4()),
        "games": False,
        "media": True,
        "firebase": "media" * 20,
    }
    owner = str(test_user.guid)
    response = await client.post(PATH, headers=user_headers, json=device)
    auth = {"Authorization": "Push " + response.json()["token"]}
    assert (await client.get(PATH, headers=auth)).status_code == 403
    assert (await client.get(PATH + "/media", headers=auth)).json() == {}
    with patch.object(
        httpx.AsyncClient, "post", return_value=httpx.Response(204)
    ) as send:
        await push._deliver(owner, await get_redis())
        assert not send.called
        for guid, kind, playing in [
            ("game", "game", True),
            ("a", "episode", True),
            ("a", "episode", True),
            ("a", "episode", False),
            ("a", "episode", True),
            ("b", "movie", True),
            (None, None, False),
            (None, None, False),
        ]:
            await push.media_changed(owner, "browser-test", guid, kind, playing)
        await asyncio.gather(*push._tasks)
        assert send.await_count == 5
        assert all(
            call.kwargs["json"] == {"token": device["firebase"]}
            for call in send.await_args_list
        )
    device.update(games=True, media=False)
    response = await client.post(PATH, headers=user_headers, json=device)
    auth = {"Authorization": "Push " + response.json()["token"]}
    assert (await client.get(PATH + "/media", headers=auth)).status_code == 403
