from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from fastapi import HTTPException

from streamarr.modules.broadcast.routes import twitch
from streamarr.modules.users.models.user import TwitchCredential

URL = "/api/coordinator/twitch"
KEY = "live_12345678_exampleOnly"
SID = "abcde0123456789f"


async def test_key_is_private(client, test_user, user_headers, db_session):
    assert (await client.get(URL)).status_code in (401, 403)
    assert (await client.get(URL, headers=user_headers)).json() == {"configured": False}
    for invalid in [KEY + "?extra", KEY + "/../", "https://example.com", 1234]:
        resp = await client.put(URL, headers=user_headers, json={"key": invalid})
        assert resp.status_code == 400 and str(invalid) not in resp.text
    resp = await client.put(URL, headers=user_headers, json={"key": KEY})
    assert resp.json() == {"configured": True}
    row = await db_session.get(TwitchCredential, test_user.guid)
    assert KEY.encode() not in row.sealed and twitch._open(row) == KEY
    with pytest.raises(HTTPException):
        twitch._open(TwitchCredential(user_id=uuid4(), sealed=row.sealed))
    with patch.object(twitch.coordinator, "owned_sessions", AsyncMock(return_value=([], None))):
        assert (await client.delete(URL, headers=user_headers)).json() == {
            "configured": False
        }


async def test_only_owner_can_start(client, test_user, user_headers):
    endpoint = f"{URL}/{SID}/start"
    with (
        patch.object(
            twitch.coordinator,
            "get_session_record",
            AsyncMock(return_value={"user_id": str(uuid4())}),
        ),
        patch.object(twitch, "_control", AsyncMock()) as ctrl,
    ):
        assert (await client.post(endpoint, headers=user_headers)).status_code == 404
        ctrl.assert_not_called()
    with (
        patch.object(
            twitch.coordinator,
            "get_session_record",
            AsyncMock(return_value={"user_id": str(test_user.guid)}),
        ),
        patch.object(
            twitch, "_control", AsyncMock(return_value={"status": "starting"})
        ) as ctrl,
    ):
        assert (await client.post(endpoint, headers=user_headers)).status_code == 409
        await client.put(URL, headers=user_headers, json={"key": KEY})
        assert (await client.post(endpoint, headers=user_headers)).json() == {
            "status": "starting"
        }
        ctrl.assert_awaited_once_with(test_user.guid, SID, "start", KEY)


async def test_device_link_and_channel_preferences(
    client, user_headers, test_user, db_session
):
    cid = "exampleclient123"
    assert (
        await client.put(URL + "/app", headers=user_headers, json={"client_id": cid})
    ).status_code == 403
    cache = AsyncMock()
    cache.set.return_value = True
    cache.eval.return_value = 1
    replies = [
        {
            "user_code": "ABCD1234",
            "device_code": "private-code",
            "expires_in": 600,
            "interval": 5,
        },
        None,
        {
            "access_token": "private-access",
            "refresh_token": "private-refresh",
            "scope": twitch.tw.SCOPES.split(),
            "expires_in": 3600,
        },
        {
            "client_id": cid,
            "user_id": "12345678",
            "login": "example",
            "scopes": twitch.tw.SCOPES.split(),
        },
        {"data": [{"stream_key": KEY}]},
        {
            "data": [
                {
                    "title": "Test",
                    "game_name": "A Game",
                    "viewer_count": 0,
                    "started_at": "2026-12-13T14:00:00Z",
                }
            ]
        },
    ]
    with (
        patch.object(twitch, "get_redis", AsyncMock(return_value=cache)),
        patch.object(twitch.tw, "client_id", AsyncMock(return_value=cid)),
        patch.object(twitch.tw, "request", AsyncMock(side_effect=replies)),
    ):
        begin = await client.post(URL + "/connect", headers=user_headers)
        assert begin.status_code == 200 and "private-code" not in begin.text
        cache.get.return_value = cache.set.call_args.args[1]
        flow = {"flow": begin.json()["flow"]}
        assert (
            await client.post(
                URL + "/activate", headers=user_headers, json={"flow": "f" * 32}
            )
        ).status_code == 410
        for expected in [False, True]:
            response = await client.post(
                URL + "/activate", headers=user_headers, json=flow
            )
            assert response.json() == {"linked": expected}
        row = await db_session.get(TwitchCredential, test_user.guid)
        assert (
            b"private-access" not in row.sealed and twitch._account(row)["key"] == KEY
        )
        account = await client.get(URL + "/account", headers=user_headers)
        assert account.json()["login"] == "example"
        assert "private-" not in account.text and KEY not in account.text
        info = await client.get(URL + "/channel", headers=user_headers)
        assert info.json()["viewers"] == 0
        assert info.json()["started_at"] == "2026-12-13T14:00:00Z"
        changed = await client.put(
            URL + "/automation",
            headers=user_headers,
            json={"automatic": True, "tags": False},
        )
        assert changed.json() == {"automatic": True, "tags": False}


async def test_twitch_game_matching_and_tags():
    from types import SimpleNamespace as Record

    game = Record(
        title="Red Dead Redemption 2",
        external_ids=[Record(provider="igdb", external_id="42")],
        genres=[
            Record(name="Action Adventure"),
            Record(name="action-adventure"),
            Record(name="Western"),
        ],
    )
    account = {"id": "123", "automatic": True, "tags": True}
    with patch.object(
        twitch.tw,
        "request",
        AsyncMock(side_effect=[{"data": [{"id": "987", "igdb_id": "42"}]}, {}]),
    ) as send:
        await twitch.tw.sync_game(account, game)
        assert send.call_args.kwargs["payload"] == {
            "game_id": "987",
            "title": game.title,
            "tags": ["RedDeadRedemption2", "ActionAdventure", "Western"],
        }
    account["tags"] = False
    game.external_ids = []
    with patch.object(
        twitch.tw,
        "request",
        AsyncMock(
            side_effect=[{"data": [{"id": "987", "name": "wrong"}]}, {"data": []}, {}]
        ),
    ) as send:
        await twitch.tw.sync_game(account, game)
        assert send.call_args.kwargs["payload"] == {"title": game.title}
    tags = twitch.tw.game_tags("X" * 40, ["test" + str(i) for i in range(20)])
    assert len(tags) == 10 and all(t.isalnum() and len(t) <= 25 for t in tags)


async def test_manual_lookup_keeps_key_off_helix(client, user_headers):
    await client.put(URL, headers=user_headers, json={"key": KEY})
    with (
        patch(
            "streamarr.modules.settings.services.store.get_igdb_credentials",
            AsyncMock(return_value=("app", "secret")),
        ),
        patch.object(
            twitch.tw,
            "request",
            AsyncMock(
                side_effect=[
                    {"access_token": "token"},
                    {"data": [{"id": "12345678", "login": "example"}]},
                ]
            ),
        ) as send,
    ):
        for _ in range(2):
            info = await client.get(URL + "/account", headers=user_headers)
            assert info.json()["login"] == "example"
            assert not info.json()["linked"]
        assert send.call_count == 2
        assert KEY not in str(send.call_args_list)


async def test_twitch_roman_sequel_fallback():
    from types import SimpleNamespace

    game = SimpleNamespace(title="Red Dead Redemption 2", external_ids=[], genres=[])
    account = {"id": "123", "automatic": True, "tags": False}
    with patch.object(
        twitch.tw,
        "request",
        AsyncMock(
            side_effect=[
                {"data": []},
                {"data": [{"name": "Red Dead Redemption II", "id": "493959"}]},
                {},
            ]
        ),
    ) as send:
        await twitch.tw.sync_game(account, game)
        assert send.call_args_list[1].kwargs["params"] == {
            "name": "Red Dead Redemption II"
        }
        assert send.call_args.kwargs["payload"] == {
            "title": game.title,
            "game_id": "493959",
        }
    assert list(twitch.tw.category_names("Game IV")) == ["Game IV", "Game 4"]
    assert list(twitch.tw.category_names("Game 2026")) == ["Game 2026"]


async def test_studio_routes_only_owner_without_platform_key(
    client, user_headers, test_user, monkeypatch
):
    uid = test_user.guid
    monkeypatch.setenv("CONTENTCREATORR_OWNER", str(uid))
    account = (await client.get(URL + "/account", headers=user_headers)).json()
    assert account["relay"] and account["configured"] and not account["linked"]
    with (
        patch.object(
            twitch.coordinator,
            "get_session_record",
            AsyncMock(return_value={"user_id": str(uid)}),
        ),
        patch.object(twitch, "_studio", AsyncMock(return_value={"ok": True})) as studio,
        patch.object(
            twitch, "_control", AsyncMock(return_value={"status": "starting"})
        ) as ctrl,
    ):
        response = await client.post(URL + "/" + SID + "/start", headers=user_headers)
        assert response.json() == {"status": "starting"}
        assert studio.await_args.args[0]["title"] == "Streamarr"
        ctrl.assert_awaited_once_with(uid, SID, "relay")
        endpoint = URL + "/" + SID + "/clip"
        assert (await client.post(endpoint, headers=user_headers)).status_code == 409
        ctrl.return_value = {"status": "live"}
        assert (await client.post(endpoint, headers=user_headers)).json() == {"status": "queued"}
        studio.assert_awaited_with(clip=True)
        metadata = {"title": "Game night", "category": "Game", "tags": ["English"]}
        edit = URL + "/" + SID + "/metadata"
        assert (await client.post(edit, headers=user_headers, json=metadata)).status_code == 200
        studio.assert_awaited_with({"sid": SID, **metadata}, edit=True)
        assert (await client.post(edit, headers=user_headers, json={**metadata, "title": " "})).status_code == 422
        for action, paused in [("pause", True), ("resume", False)]:
            studio.return_value = {"paused": paused}
            result = await client.post(URL + "/" + SID + "/" + action, headers=user_headers)
            assert result.json() == {"status": "paused" if paused else "live"}
            studio.assert_awaited_with({"sid": SID, "paused": paused}, pause=True)
        monkeypatch.setenv("CONTENTCREATORR_URL", "https://studio.example/")
        studio.return_value = {"ticket": "test", "ignored": "private"}
        for device in ("facecam", "mic"):
            target = URL + "/" + SID + "/" + device
            result = await client.post(target, headers=user_headers)
            assert result.json() == {
                "ticket": "test",
                "url": "wss://studio.example/api/streamarr/device",
            }
            studio.assert_awaited_with({"device": device, "sid": SID}, device=True)
        ctrl.return_value = {"status": "off"}
        assert (await client.post(target, headers=user_headers)).status_code == 409
        ctrl.return_value = {"status": "live"}
        monkeypatch.setenv("CONTENTCREATORR_OWNER", str(uuid4()))
        assert (await client.post(endpoint, headers=user_headers)).status_code == 403
        assert (await client.post(target, headers=user_headers)).status_code == 403
    monkeypatch.setenv("CONTENTCREATORR_OWNER", str(uuid4()))
    assert (
        not (await client.get(URL + "/account", headers=user_headers))
        .json()
        .get("relay")
    )
