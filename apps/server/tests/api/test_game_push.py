import asyncio
import hashlib
import time
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
import pytest

from streamarr.infrastructure.cache.redis_client import get_redis
from streamarr.modules.gaming.services import game_push as push
from streamarr.modules.link.services import cloud

PATH = "/api/coordinator/sessions/push"


@pytest.mark.asyncio
async def test_reconnect_replaces_only_the_same_installation_even_at_capacity():
    redis = await get_redis()
    owner = str(uuid4())
    slots = push.PREFIX + "devices:" + owner
    clear = "firebase-rotation-" * 8
    other_user = await push.register(str(uuid4()), str(uuid4()), clear)
    legacy = await push.register(owner, str(uuid4()), clear)
    others = [await push.register(owner, str(uuid4()), None) for _ in range(15)]
    with pytest.raises(ValueError, match="Too many"):
        await push.register(owner, str(uuid4()), None)
    linked = await push.register(owner, str(uuid4()), clear, login_device="pixel")
    assert not await push.resolve(legacy)
    assert await push.resolve(other_user)
    local = await push.register(
        owner, str(uuid4()), None, login_device="pixel", media=True
    )
    assert not await push.resolve(linked)
    assert await push.scopes(local) == {"games": True, "media": True}
    assert await redis.zcard(slots) == 16
    for token in others:
        assert await push.resolve(token)


@pytest.mark.asyncio
async def test_gone_and_missing_credentials_free_their_slots(monkeypatch):
    redis = await get_redis()
    owner = str(uuid4())
    slots = push.PREFIX + "devices:" + owner
    monkeypatch.setenv("STREAMARR_PUSH_BRIDGE_URL", "https://bridge.example")
    token = await push.register(owner, str(uuid4()), "firebase" * 10, media=True)
    with patch.object(httpx.AsyncClient, "post", return_value=httpx.Response(410)):
        assert await push._deliver(owner, redis, "media")
    assert not await push.resolve(token)
    assert await redis.zcard(slots) == 0
    assert await redis.zscore(push.OWNERS, owner) is None
    stale = await push.register(owner, str(uuid4()), None)
    await redis.delete(push.credential_key(stale))
    await push.register(owner, str(uuid4()), None)
    assert await redis.zcard(slots) == 1


@pytest.mark.asyncio
async def test_late_gone_response_cannot_revoke_a_fresh_registration():
    redis = await get_redis()
    owner, device = str(uuid4()), str(uuid4())
    old = await push.register(owner, device, None)
    fresh = await push.register(owner, device, None)
    await push._unregister_key(redis, push.credential_key(old))
    assert await push.resolve(fresh)
    assert await redis.zcard(push.PREFIX + "devices:" + owner) == 1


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
        "streamarr.modules.gaming.services.session_updates.owned_sessions",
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
async def test_only_hosted_firebase_requires_link(
    client, user_headers, monkeypatch, tmp_path
):
    monkeypatch.delenv("STREAMARR_PUSH_BRIDGE_URL", raising=False)
    monkeypatch.setenv("STREAMARR_CLOUD_DIR", str(tmp_path))
    assert push.bridge_url() == "https://api.streamarr.luebke.dev/push"
    status = AsyncMock(return_value={"connected": False})
    monkeypatch.setattr(cloud, "request", status)
    body = {"device": str(uuid4()), "firebase": "abc" * 30}
    assert (await client.post(PATH, headers=user_headers, json=body)).status_code == 403
    assert (
        await client.post(PATH, headers=user_headers, json={"device": body["device"]})
    ).status_code == 200
    status.assert_not_called()
    cloud.key(create=True)
    assert (await client.post(PATH, headers=user_headers, json=body)).status_code == 403
    status.return_value = {"connected": True, "plan": "base", "relay_allowed": False}
    assert (await client.post(PATH, headers=user_headers, json=body)).status_code == 200


@pytest.mark.asyncio
async def test_hosted_wakes_bind_one_device_without_sending_metadata(
    monkeypatch, tmp_path
):
    monkeypatch.delenv("STREAMARR_PUSH_BRIDGE_URL", raising=False)
    monkeypatch.setenv("STREAMARR_CLOUD_DIR", str(tmp_path))
    owner = str(uuid4())
    redis = await get_redis()
    token = "test-token" * 8
    await push.register(owner, str(uuid4()), token, media=True)
    with patch.object(
        httpx.AsyncClient, "post", return_value=httpx.Response(204)
    ) as send:
        assert await push._deliver(owner, redis, "media")
        send.assert_not_awaited()
        private = cloud.key(create=True)
        bindings = set()
        for scope in ("media", "games"):
            assert await push._deliver(owner, redis, scope)
            body = send.call_args.kwargs["json"]
            assert set(body) == {"token", "proof"}
            assert body["token"] == token
            proof = body["proof"]
            assert proof["key"] == cloud.public(private)
            assert owner not in str(proof) and token not in str(proof)
            nonce = proof["nonce"]
            assert proof["approval"] == cloud.encode(
                hashlib.sha256(f"{nonce}:{token}".encode()).digest()
            )
            bindings.add(proof["approval"])
        assert len(bindings) == 2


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
async def test_live_socket_uses_redis_owner_channel(
    client, user_headers, test_user, test_db_engine
):
    import socket
    from contextlib import asynccontextmanager

    import uvicorn
    import websockets
    from fastapi import FastAPI
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from streamarr.modules.gaming.routes import game_push

    @asynccontextmanager
    async def session():
        async with async_sessionmaker(test_db_engine)() as db:
            yield db

    app = FastAPI()
    app.include_router(game_push.router, prefix="/api/coordinator")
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
        ready = asyncio.Event()

        class TestServer(uvicorn.Server):
            async def startup(self, sockets=None):
                await super().startup(sockets=sockets)
                ready.set()

        server = TestServer(
            uvicorn.Config(
                app, lifespan="off", log_level="error", ws="websockets-sansio"
            )
        )
        task = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            async with asyncio.timeout(7):
                await ready.wait()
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
async def test_push_reconciliation_rejects_binary_identifiers():
    redis = await get_redis()
    await redis.zadd(push.OWNERS, {"owner": time.time() + 3600})
    with (
        patch.object(redis, "zrange", new_callable=AsyncMock, return_value=[b"owner"]),
        patch.object(push, "sync_owner", new_callable=AsyncMock) as sync,
        pytest.raises(TypeError, match="text identifier"),
    ):
        await push.sync_registered(push.InactivitySettings())
    sync.assert_not_awaited()


@pytest.mark.asyncio
async def test_push_reconciliation_keeps_pending_revisions_with_their_owners():
    redis = await get_redis()
    owners = [str(uuid4()) for _ in range(10)]
    expires = time.time() + 3600
    await redis.zadd(
        push.OWNERS, {owner: expires + i for i, owner in enumerate(owners)}
    )
    pending = {owners[1]: "first", owners[7]: "boundary", owners[9]: "last"}
    await redis.mset(
        {push.PREFIX + "pending-media:" + owner: rev for owner, rev in pending.items()}
    )
    with (
        patch.object(push, "_send_media", new_callable=AsyncMock) as send,
        patch.object(push, "sync_owner", new_callable=AsyncMock) as sync,
    ):
        await push.sync_registered(push.InactivitySettings())

    assert {args.args[0] for args in sync.await_args_list} == set(owners)
    assert send.await_count == len(pending)
    for owner, revision in pending.items():
        send.assert_any_await(owner, redis, revision)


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
    from streamarr.modules.auth.security.token_revocation import (
        revoke_user_refresh_tokens,
    )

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
    from streamarr.modules.auth.security.jwt_handler import jwt_handler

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
        patch("streamarr.core.database.sessionmanager.session") as session,
        patch(
            "streamarr.modules.notifications.services.notification.NotificationService.create"
        ) as create,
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
async def test_media_only_scope_and_transitions(
    client, user_headers, test_user, monkeypatch
):
    monkeypatch.setenv("STREAMARR_PUSH_BRIDGE_URL", "https://bridge.example")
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
    media_url = f"{PATH}/media?local_device={device['device']}"
    media = await client.get(media_url, headers=auth)
    assert media.status_code == 200
    assert media.json() == {"sessions": []}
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
    assert (await client.get(media_url, headers=auth)).status_code == 403


@pytest.mark.asyncio
async def test_device_sign_ins_are_private_and_device_revocation_is_scoped(monkeypatch):
    from unittest.mock import AsyncMock

    owner, guid = str(uuid4()), str(uuid4())
    monkeypatch.setattr(push, "_wake_media", AsyncMock())
    phone = await push.register(
        owner, str(uuid4()), None, media=True, login_device="phone"
    )
    tv = await push.register(owner, str(uuid4()), None, media=True, login_device="tv")
    await push.device_changed(owner, "tv", guid, False)
    assert await push.pending_logins(phone) == [guid]
    assert await push.pending_logins(phone) == []
    assert await push.pending_logins(tv) == []
    await push.device_changed(owner, "tv", guid, True)
    assert await push.resolve(tv) is None
    assert await push.resolve(phone)
