"""The save gateway cannot accept identities, app commands or paths from the client."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import httpx
import pytest
from fastapi import HTTPException

from streamarr.modules.gaming.services import game_saves as saves


@pytest.fixture
def shared(monkeypatch):
    cap = SimpleNamespace(roles={"gaming"}, games=4, game_limit=4)
    node = SimpleNamespace(
        url="https://runner.invalid",
        secret=True,
        policy=cap,
        sample=AsyncMock(return_value=cap),
        headers=Mock(return_value={"Authorization": "Bearer test-only"}),
    )
    client = AsyncMock()
    monkeypatch.setattr(saves.runners, "hosts", AsyncMock(return_value=[node]))
    monkeypatch.setattr(
        saves, "get_pinned_async_client", AsyncMock(return_value=client)
    )
    return node, client


async def test_storage_needs_a_gaming_host_but_not_an_available_stream_slot(shared):
    node, client = shared
    owner, title = str(uuid4()), str(uuid4())
    app = f"{owner}-steam"
    client.post.return_value = httpx.Response(
        200, json={"versions": []}, request=httpx.Request("POST", node.url)
    )
    result = await saves.request(
        None,
        owner,
        title,
        app,
        {"title": "Game"},
        saves.Settings(action="settings", automatic=True, keep=3),
    )
    assert result == {"versions": []}
    node.headers.assert_called_once_with(owner, scope=f"coordinator:saves:{title}")
    (url,) = client.post.await_args.args
    assert url == f"{node.url}/api/game-saves"
    kwargs = client.post.await_args.kwargs
    assert (
        kwargs["headers"] == node.headers.return_value
        and not kwargs["follow_redirects"]
    )
    assert kwargs["json"] == {
        "game": title,
        "app": app,
        "target": {"title": "Game"},
        "action": "settings",
        "automatic": True,
        "keep": 3,
    }


async def test_a_restore_is_never_replayed_or_sent_without_confirmation(shared):
    node, client = shared
    owner, title = str(uuid4()), str(uuid4())
    command = saves.Restore(
        action="restore", confirmed=False, version="1" * 19, revision="a" * 64
    )
    with pytest.raises(HTTPException) as error:
        await saves.request(None, owner, title, "profile", {}, command)
    assert error.value.status_code == 422
    node.headers.assert_not_called()
    command.confirmed = True
    client.post.side_effect = httpx.ReadTimeout("operation timed out")
    with pytest.raises(HTTPException) as error:
        await saves.request(None, owner, title, "profile", {}, command)
    assert error.value.status_code == 503
    client.post.assert_awaited_once()


def test_save_target_never_forwards_environment_or_mounts():
    item = SimpleNamespace(title="Game", original_title="Original", extra_data={})
    config = {
        "state_scope": "user",
        "app_env": {"STEAM_STARTUP_FLAGS": "-applaunch 144", "RETRO_ROM": "/file"},
        "launcher_binding": SimpleNamespace(launcher="steam"),
        "app_mounts": ["private"],
    }
    assert saves.target(item, config) == {
        "title": "Original",
        "store": "steam",
        "steam_id": 144,
    }
    assert "folders" not in saves.target(
        item, {"state_scope": "game", "app_env": {"RETRO_ROM": "/file"}}
    )
    storage = {"folders": ["saves", "states"], "emulator": "libretro"}
    assert "folders" not in saves.target(item, {**config, "save_storage": storage})
    assert "folders" not in saves.target(
        item, {"state_scope": "user", "save_storage": storage}
    )
    assert (
        saves.target(item, {"state_scope": "game", "save_storage": storage})["folders"]
        == storage["folders"]
    )


async def test_managed_game_backups_and_restores_use_only_the_build_host(shared):
    node, client = shared
    node.id = "unrelated"
    with pytest.raises(HTTPException) as unavailable:
        await saves.request(
            None,
            str(uuid4()),
            str(uuid4()),
            "home",
            {},
            saves.Operation(action="backup"),
            host="dedicated",
        )
    assert unavailable.value.status_code == 503
    node.sample.assert_not_awaited()
    client.post.assert_not_awaited()
    node.id = "dedicated"
    assert await saves._host(None, "dedicated") is node
