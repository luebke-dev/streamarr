from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from sqlalchemy import select

from streamarr.integrations.launchers.agent import write_report
from streamarr.integrations.launchers.inventory import Installation, encode
from streamarr.modules.gaming.models.container_profile import ContainerProfile
from streamarr.modules.gaming.services import (
    launchers,
    session_control,
    session_updates,
)
from streamarr.modules.libraries.models.library import Library
from streamarr.modules.media.models.media import MediaItem

API = "/api/coordinator"
ADMIN = "/api/game-runtimes"
ROUTE = "streamarr.modules.gaming.routes.coordinator"


@pytest.mark.usefixtures("games")
@pytest.mark.parametrize("scope", ["user", "game"])
async def test_game_ids_are_bound_to_installed_owner_and_same_home(
    client,
    admin_headers,
    user_headers,
    test_user,
    test_superuser,
    db_session,
    tmp_path,
    monkeypatch,
    scope,
):
    monkeypatch.setenv("COORDINATOR_STATE_DIR", str(tmp_path))
    template = launchers.BY_KEY["steam"]
    flags = "-bigpicture -nochatui steam://rungameid/{app_ref}"
    await publish(
        client,
        admin_headers,
        "steam",
        state_scope=scope,
        env={"STEAM_STARTUP_FLAGS": flags},
    )
    profile = await db_session.scalar(
        select(ContainerProfile).where(ContainerProfile.launcher == "steam")
    )
    binding = launchers.binding_id(profile, template)
    game = Installation("steam", "321", "My game — example")
    grant = await client.put(
        f"/api/users/{test_user.guid}/permission-overrides",
        headers=admin_headers,
        json={"game_launchers_enabled": True},
    )
    assert grant.status_code == 200
    dirs = {}
    targets = []
    for who, headers in ((test_user, user_headers), (test_superuser, admin_headers)):
        initial = (await client.get(f"{API}/launchers", headers=headers)).json()
        assert initial[0]["games"] == []
        folder = (
            tmp_path
            / "apps_state"
            / ".launcher_inventory"
            / str(who.guid)
            / str(binding)
        )
        dirs[who.guid] = folder
        folder.mkdir(parents=True)
        write_report(
            folder, encode(template, [game, Installation("steam", "321;bad", "Wrong")])
        )
        row = (await client.get(f"{API}/launchers", headers=headers)).json()[0]
        [entry] = row["games"]
        target = entry["guid"]
        targets.append(target)
        assert entry == {
            "guid": str(game.target(template, who.guid, binding)),
            "title": game.title,
            "direct": True,
        }
        assert launchers.identify(target) == template
        detail = (await client.get(f"/api/media/{target}", headers=headers)).json()
        assert detail["title"] == game.title
        assert detail["extra_data"] == {"launcher": "steam"}
        status = await client.get(f"{API}/steam/status", headers=headers)
        assert status.json()["linked"] and status.json()["games"] == 1
    assert targets[0] != targets[1]
    with patch(
        f"{ROUTE}.launch_session", AsyncMock(return_value={"session_id": "test"})
    ) as start:
        for path in (f"{API}/launch/{targets[1]}", f"{API}/preflight/{targets[1]}"):
            assert (
                await client.post(path, headers=user_headers, json={})
            ).status_code == 404
        assert (
            await client.get(f"/api/media/{targets[0]}", headers=admin_headers)
        ).status_code == 404
        start.assert_not_awaited()
        url = f"{API}/launch/{targets[0]}"
        result = await client.post(url, headers=user_headers, json={})
        assert result.status_code == 200, result.text
        sent = start.await_args.kwargs
        assert (
            sent["app_id"]
            == f"{test_user.guid}-{template.guid if scope == 'game' else 'steam'}"
        )
        assert sent["media_id"] == targets[0]
        assert (
            sent["app_env"]["STEAM_STARTUP_FLAGS"]
            == "-bigpicture -nochatui steam://rungameid/321"
        )
        assert sent["app_env"]["STREAMARR_LAUNCHER_BINDING"] == str(binding)
        assert (
            await db_session.scalar(
                select(MediaItem).where(MediaItem.title == game.title)
            )
        ) is None
        write_report(dirs[test_user.guid], encode(template, []))
        assert (
            await client.post(url, headers=user_headers, json={})
        ).status_code == 404
        start.assert_awaited_once()
    # The explicit import may only publish the admin's own installations,
    # never the other account's inventory or an invalid id from the container.
    with patch(f"{ROUTE}.import_steam_games", AsyncMock(return_value={})) as importer:
        rejected = await client.post(f"{API}/steam/import", headers=user_headers)
        assert rejected.status_code == 403
        importer.assert_not_awaited()
        published = await client.post(f"{API}/steam/import", headers=admin_headers)
        assert published.status_code == 200 and published.json()["read"] == 1
        assert importer.await_args.args[1] == [
            {"app_id": "321", "name": game.title, "installed": True}
        ]
    assert (await client.get(f"{API}/steam/status", headers=user_headers)).json()[
        "games"
    ] == 0


@pytest.mark.usefixtures("games")
async def test_stock_launcher_still_opens_without_a_report_mount(client, admin_headers):
    template = launchers.BY_KEY["steam"]
    profile = await publish(
        client,
        admin_headers,
        "steam",
        docker_image=template.preset()["base_image"],
        env={
            "STREAMARR_LAUNCHER_BINDING": str(uuid4()),
            "STEAM_STARTUP_FLAGS": "-bigpicture",
        },
    )
    with patch(
        f"{ROUTE}.launch_session", AsyncMock(return_value={"session_id": "test"})
    ) as start:
        response = await client.post(
            f"{API}/launch/{template.guid}", headers=admin_headers, json={}
        )
        assert response.status_code == 200
        assert start.await_args.kwargs["app_env"] == {
            "STEAM_STARTUP_FLAGS": "-bigpicture"
        }
        assert start.await_args.kwargs["docker_image"] == profile["docker_image"]
    status = await client.get(f"{API}/steam/status", headers=admin_headers)
    assert not status.json()["linked"]


def test_regular_games_do_not_receive_inventory_mounts():
    assert launchers.launch_environment(
        {
            "NORMAL": "value",
            "STREAMARR_LAUNCHER_BINDING": str(uuid4()),
            "STREAMARR_LAUNCHER": "steam",
        },
        None,
    ) == {"NORMAL": "value"}


def test_shared_lutris_image_keeps_distinct_profiles_and_reports():
    battle = launchers.BY_KEY["battlenet"]
    ea = launchers.BY_KEY["ea-app"]
    assert (
        battle.agent_image == ea.agent_image == launchers.BY_KEY["lutris"].agent_image
    )
    assert battle.preset()["env"]["LUTRIS_ARGS"] == "lutris:battlenet"
    assert ea.preset()["env"]["LUTRIS_ARGS"] == "lutris:ea-app"
    profile = ContainerProfile(
        guid=uuid4(),
        launcher=battle.key,
        name="store",
        state_scope="user",
        runtime_profile="gow-app",
        docker_image=battle.agent_image,
    )
    battle_env = launchers.launch_environment({}, profile)
    profile.launcher = ea.key
    ea_env = launchers.launch_environment({}, profile)
    assert battle_env["STREAMARR_LAUNCHER"] == battle.key
    assert ea_env["STREAMARR_LAUNCHER"] == ea.key
    assert (
        battle_env["STREAMARR_LAUNCHER_BINDING"] != ea_env["STREAMARR_LAUNCHER_BINDING"]
    )

    profile.docker_image = "mirror/streamarr-launcher-battlenet:v1"
    assert launchers.has_inventory(profile, battle)
    assert not launchers.has_inventory(profile, ea)
    profile.docker_image = "mirror/streamarr-game-lutris@sha256:" + "1" * 64
    assert launchers.has_inventory(profile, ea)
    assert not launchers.has_inventory(profile, launchers.BY_KEY["steam"])


@pytest.mark.usefixtures("games")
async def test_game_with_no_direct_start_cannot_override_the_launcher(
    client, admin_headers, test_superuser, db_session, tmp_path, monkeypatch
):
    monkeypatch.setenv("COORDINATOR_STATE_DIR", str(tmp_path))
    launcher = launchers.BY_KEY["battlenet"]
    await publish(client, admin_headers, "battlenet")
    profile = await db_session.scalar(
        select(ContainerProfile).where(ContainerProfile.launcher == launcher.key)
    )
    folder = (
        tmp_path
        / "apps_state"
        / ".launcher_inventory"
        / str(test_superuser.guid)
        / str(launchers.binding_id(profile, launcher))
    )
    folder.mkdir(parents=True)
    write_report(
        folder,
        encode(
            launcher,
            [
                Installation("battlenet", "wow", "Example Game"),
                Installation("lutris", "123", "Lutris game"),
            ],
        ),
    )
    rows = (await client.get(f"{API}/launchers", headers=admin_headers)).json()
    store, lutris = next(row["games"] for row in rows if row["launcher"] == "battlenet")
    assert not store["direct"] and lutris["direct"]
    with patch(
        f"{ROUTE}.launch_session", AsyncMock(return_value={"session_id": "test"})
    ) as start:
        assert (
            await client.post(
                f"{API}/launch/{store['guid']}", headers=admin_headers, json={}
            )
        ).status_code == 404
        start.assert_not_awaited()
        assert (
            await client.post(
                f"{API}/launch/{lutris['guid']}", headers=admin_headers, json={}
            )
        ).status_code == 200
        assert (
            start.await_args.kwargs["app_env"]["LUTRIS_ARGS"] == "lutris:rungameid/123"
        )
        assert profile.env["LUTRIS_ARGS"] == "lutris:battlenet"


@pytest.fixture
async def games(db_session):
    now = datetime.now(UTC)
    row = Library(
        name="Games",
        type="GAMES",
        plugin_id="games",
        path="/games",
        enabled=True,
        created_at=now,
        updated_at=now,
    )
    db_session.add(row)
    await db_session.commit()
    return row


async def publish(client, headers, key, **overrides):
    presets = await client.get(f"{ADMIN}/launcher-presets", headers=headers)
    assert presets.status_code == 200
    preset = next(row for row in presets.json() if row["launcher"] == key)
    created = await client.post(ADMIN, headers=headers, json={**preset, **overrides})
    assert created.status_code == 201, created.text
    return created.json()


@pytest.mark.usefixtures("games")
async def test_profile_opt_in_and_discovery(client, admin_headers, db_session):
    await publish(client, admin_headers, "lutris", name="custom-game", launcher=None)
    initial = (await client.get(f"{API}/launchers", headers=admin_headers)).json()
    assert [row["launcher"] for row in initial] == list(launchers.BY_KEY)
    assert all(not row["available"] and row["games"] == [] for row in initial)
    await publish(client, admin_headers, "battlenet")
    steam = await publish(client, admin_headers, "steam")
    rows = await client.get(f"{API}/launchers", headers=admin_headers)
    assert rows.headers["cache-control"] == "private, no-store"
    assert [row["title"] for row in rows.json() if row["available"]] == [
        "Steam",
        "Battle.net",
    ]
    assert all(
        set(row) == {"title", "launcher", "guid", "available", "games"}
        for row in rows.json()
    )
    target = rows.json()[0]["guid"]
    item = await client.get(f"/api/media/{target}", headers=admin_headers)
    assert item.status_code == 200
    assert item.json()["extra_data"] == {"launcher": "steam"}
    assert item.json()["media_type"] == "GAMES"
    assert (
        await db_session.scalar(select(MediaItem).where(MediaItem.title == "Steam"))
        is None
    )
    assert (
        await client.get(f"{API}/platforms/{target}", headers=admin_headers)
    ).json() == []
    url = f"{ADMIN}/{steam['guid']}"
    saved = await client.put(url, headers=admin_headers, json={"kind": "steam"})
    assert saved.json()["launcher"] == "steam"
    removed = await client.put(url, headers=admin_headers, json={"launcher": None})
    assert removed.json()["launcher"] is None
    assert (
        await client.get(f"/api/media/{target}", headers=admin_headers)
    ).status_code == 404
    assert (
        await client.post(f"{API}/launch/{target}", headers=admin_headers, json={})
    ).status_code == 404


async def test_launcher_access_is_enforced_everywhere(
    client, games, admin_headers, user_headers, test_user, db_session
):
    await publish(client, admin_headers, "heroic")
    target = str(launchers.BY_KEY["heroic"].guid)
    assert (
        await client.get(f"{ADMIN}/launcher-presets", headers=user_headers)
    ).status_code == 403
    assert (await client.get(f"{API}/launchers")).status_code == 401
    assert (await client.get(f"{API}/launchers", headers=user_headers)).json() == []
    with patch(f"{ROUTE}.launch_session") as launch:
        for path in (f"{API}/launch/{target}", f"{API}/preflight/{target}"):
            assert (
                await client.post(path, headers=user_headers, json={})
            ).status_code == 404
        launch.assert_not_called()
    for path in (f"{API}/platforms/{target}", f"/api/media/{target}"):
        assert (await client.get(path, headers=user_headers)).status_code == 404
    record = {"user_id": str(test_user.guid), "media_id": target}
    with patch(f"{ROUTE}.get_session_record", AsyncMock(return_value=record)):
        r = await client.post(
            f"{API}/reconnect", headers=user_headers, json={"session_id": str(uuid4())}
        )
        assert r.status_code == 404
    games.enabled = False
    await db_session.commit()
    assert (await client.get(f"{API}/launchers", headers=admin_headers)).json() == []
    assert (
        await client.post(f"{API}/launch/{target}", headers=admin_headers, json={})
    ).status_code == 404


@pytest.mark.usefixtures("games")
async def test_individual_grant_does_not_override_playback_restrictions(
    client, admin_headers, user_headers, test_user, db_session
):
    await publish(client, admin_headers, "battlenet")
    target = str(launchers.BY_KEY["battlenet"].guid)
    endpoint = f"/api/users/{test_user.guid}/permission-overrides"
    grant = {"game_launchers_enabled": True}

    async def allowed(expected):
        perms = await client.get("/api/users/me/permissions", headers=user_headers)
        assert perms.json()["game_launchers_enabled"] is expected
        rows = await client.get(f"{API}/launchers", headers=user_headers)
        assert len(rows.json()) == (len(launchers.LAUNCHERS) if expected else 0)
        assert [row["guid"] for row in rows.json() if row["available"]] == (
            [target] if expected else []
        )
        detail = await client.get(f"/api/media/{target}", headers=user_headers)
        assert detail.status_code == (200 if expected else 404)
        if not expected:
            response = await client.post(
                f"{API}/launch/{target}", headers=user_headers, json={}
            )
            assert response.status_code == 404

    async def update(data):
        response = await client.put(endpoint, headers=admin_headers, json=data)
        assert response.status_code == 200
        return response.json()

    assert (
        await client.put(endpoint, headers=user_headers, json=grant)
    ).status_code == 403
    await allowed(False)
    assert (await update(grant))["game_launchers_enabled"] is True
    await allowed(True)
    await update({"allowed_libraries": ["movies"]})
    await allowed(False)
    await update({"allowed_libraries": ["games"], "max_game_streams": 0})
    await allowed(False)
    await update({"max_game_streams": 1})
    await allowed(True)
    test_user.parental_max_age = 17
    await db_session.commit()
    await allowed(False)
    await update({"game_launchers_enabled": False})
    test_user.parental_max_age = None
    await db_session.commit()
    await allowed(False)


@pytest.mark.parametrize("key", list(launchers.BY_KEY))
@pytest.mark.usefixtures("games")
async def test_launcher_reuses_game_session(client, admin_headers, test_superuser, key):
    profile = await publish(client, admin_headers, key)
    target = str(launchers.BY_KEY[key].guid)
    url = f"{API}/launch/{target}"
    with (
        patch(
            f"{ROUTE}.launch_session", AsyncMock(return_value={"session_id": "session"})
        ) as start,
        patch.object(session_control.ViewingHistoryService, "start_game") as history,
        patch.object(session_control, "playback_changed") as changed,
        patch.object(session_control, "queue_sync") as sync,
    ):
        assert (
            await client.post(url, headers=admin_headers, json={"platform": "n64"})
        ).status_code == 400
        start.assert_not_called()
        r = await client.post(
            url, headers=admin_headers, json={"width": 2560, "height": 1440}
        )
        assert r.status_code == 200, r.text
        start.assert_awaited_once()
        history.assert_not_called()
        changed.assert_awaited_once_with()
        sync.assert_awaited_once_with(str(test_superuser.guid))
    sent = start.await_args.kwargs
    assert sent["app_id"] == f"{test_superuser.guid}-{profile['name']}"
    assert sent["media_id"] == target
    assert sent["app_env"]["STREAMARR_LAUNCHER"] == key
    assert sent["app_env"]["STREAMARR_LAUNCHER_BINDING"]
    assert sent["docker_image"] == profile["docker_image"]
    assert sent["width"] == 2560
    assert "{app_ref}" not in str(sent["app_env"])
    if key in {
        "battlenet",
        "ea-app",
        "ubisoft-connect",
        "rockstar-games-launcher",
        "epic-games-store",
        "gog-galaxy",
        "itchio",
    }:
        assert sent["app_env"]["LUTRIS_ARGS"] == f"lutris:{key}"
        assert sent["app_env"]["WOLF_LUTRIS_GAMEPAD_UI_ENABLE"] == "0"
        assert sent["app_env"]["WOLF_LUTRIS_SKIP_CREATE_DIRS"] == "1"
    if key == "steam":
        assert "STEAM_STARTUP_FLAGS" not in (sent["app_env"] or {})


@pytest.mark.usefixtures("games")
async def test_store_does_not_evict_a_game_on_the_same_profile(
    client, admin_headers, test_superuser
):
    from streamarr.modules.gaming.services import coordinator

    await publish(client, admin_headers, "steam")
    owner = str(test_superuser.guid)
    target = str(launchers.BY_KEY["steam"].guid)
    path = f"{API}/launch/{target}"
    app_id = f"{owner}-steam"
    sid, game = str(uuid4()), str(uuid4())
    await coordinator.record_session(
        user_id=owner,
        session_id=sid,
        media_id=game,
        app_id=app_id,
        runner_id="other-host",
    )
    try:
        with (
            patch(f"{ROUTE}.owned_sessions", AsyncMock()),
            patch(f"{ROUTE}.launch_session") as launch,
        ):
            response = await client.post(path, headers=admin_headers, json={})
            assert response.status_code == 423
            launch.assert_not_called()
            assert (await coordinator.get_session_record(sid))["media_id"] == game
    finally:
        await coordinator.release_session(sid)
    with patch(f"{ROUTE}.launch_session", side_effect=coordinator.ProfileInUse):
        response = await client.post(path, headers=admin_headers, json={})
        assert response.status_code == 423
    cache = await coordinator.get_redis()
    assert await cache.zcard(coordinator._user_set_key(owner)) == 0


async def test_launcher_mapping_validation(client, admin_headers):
    steam = await publish(client, admin_headers, "steam")
    new = {**steam, "name": "another"}
    wrong_mode = {**new, "launcher": "battlenet", "runtime_profile": "gow-steam"}
    assert (
        await client.post(ADMIN, headers=admin_headers, json=wrong_mode)
    ).status_code == 422
    assert (
        await client.post(ADMIN, headers=admin_headers, json=new)
    ).status_code == 409
    for update in (
        {"launcher": "shell"},
        {"kind": "libretro"},
        {"runtime_profile": "none"},
    ):
        response = await client.put(
            f"{ADMIN}/{steam['guid']}", headers=admin_headers, json=update
        )
        assert response.status_code == 422


@pytest.mark.usefixtures("games")
async def test_unpublished_launcher_loses_session_cards_and_reconnect(
    client, admin_headers, test_superuser, db_session
):
    profile = await publish(client, admin_headers, "battlenet")
    owner = str(test_superuser.guid)
    target = str(launchers.BY_KEY["battlenet"].guid)
    active = {
        "media_id": target,
        "session_id": str(uuid4()),
        "title": "Battle.net",
        "devices": 1,
    }
    game = {
        "media_id": str(uuid4()),
        "session_id": str(uuid4()),
        "title": "Desktop game",
        "devices": 0,
    }
    record = {"user_id": owner, "media_id": target}
    with patch.object(
        session_updates, "owned_sessions", AsyncMock(return_value=([active, game], []))
    ):
        response = await client.get(f"{API}/sessions", headers=admin_headers)
        assert [row["media_id"] for row in response.json()] == [
            target,
            game["media_id"],
        ]
        assert (
            len(await session_updates.session_cards(owner, db_session, previews=True))
            == 2
        )
        url = f"{ADMIN}/{profile['guid']}"
        saved = await client.put(url, headers=admin_headers, json={"launcher": None})
        assert saved.status_code == 200
        assert (await client.get(f"{API}/sessions", headers=admin_headers)).json() == [
            game
        ]
        assert await session_updates.session_cards(
            owner, db_session, previews=True
        ) == [game]
    with patch(f"{ROUTE}.get_session_record", AsyncMock(return_value=record)):
        denied = await client.post(
            f"{API}/reconnect",
            headers=admin_headers,
            json={"session_id": active["session_id"]},
        )
        assert denied.status_code == 404


async def test_store_session_cannot_create_catalog_history(db_session, test_superuser):
    sid = str(uuid4())
    target = str(launchers.BY_KEY["steam"].guid)
    meta = {
        "user_id": str(test_superuser.guid),
        "media_id": target,
        "started_at": "1000",
    }
    with (
        patch.object(
            session_control, "get_session_record", AsyncMock(return_value=meta)
        ),
        patch.object(
            session_control,
            "stop_session",
            AsyncMock(return_value={"status": "stopped"}),
        ),
        patch.object(session_control, "release_session", AsyncMock(return_value=meta)),
        patch.object(session_control, "playback_changed", AsyncMock()),
        patch.object(session_control, "queue_sync", AsyncMock()),
        patch.object(session_control, "ViewingHistoryService") as history,
    ):
        await session_control.checkpoint_game(db_session, sid, meta, 30, leaving=True)
        result = await session_control.stop_game(
            sid, db_session, test_superuser, end=True
        )
        assert result["status"] == "stopped"
        history.assert_not_called()
