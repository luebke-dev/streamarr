from datetime import UTC, datetime
from unittest.mock import AsyncMock, Mock, patch
from uuid import uuid4

import pytest
from sqlalchemy import select

from streamarr.integrations.launchers.agent import write_report
from streamarr.integrations.launchers.inventory import Installation, encode
from streamarr.modules.gaming.models.container_profile import ContainerProfile
from streamarr.modules.gaming.services import (
    launchers,
    runner_packages,
    session_control,
    session_updates,
)
from streamarr.modules.libraries.models.library import Library
from streamarr.modules.media.models.media import MediaItem

API = "/api/coordinator"
LIB = "/api/libraries/games/config"
ADMIN = "/api/game-runtimes"
ROUTE = "streamarr.modules.gaming.routes.coordinator"


@pytest.fixture(autouse=True)
def verified_test_packages(monkeypatch):
    # No vendor network access. The API still selects and validates the packages.
    monkeypatch.setattr(runner_packages, "acquire", runner_packages.package_key)


@pytest.mark.usefixtures("games")
async def test_game_ids_are_bound_to_installed_owner_and_same_home(
    client,
    admin_headers,
    user_headers,
    test_user,
    test_superuser,
    db_session,
    tmp_path,
    monkeypatch,
):
    monkeypatch.setenv("COORDINATOR_STATE_DIR", str(tmp_path))
    template = launchers.BY_KEY["steam"]
    flags = "-bigpicture -nochatui steam://rungameid/{app_ref}"
    await publish(
        client,
        admin_headers,
        "steam",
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
        available = await client.get(
            f"/api/media/{target}/availability", headers=headers
        )
        assert (
            available.status_code == 200 and available.json()["target_guid"] == target
        )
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
        assert (
            await client.get(
                f"/api/media/{targets[0]}/availability", headers=admin_headers
            )
        ).status_code == 404
        start.assert_not_awaited()
        url = f"{API}/launch/{targets[0]}"
        result = await client.post(url, headers=user_headers, json={})
        assert result.status_code == 200, result.text
        sent = start.await_args.kwargs
        assert sent["app_id"] == f"{test_user.guid}-steam"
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
        with patch(
            f"{ROUTE}.game_saves.request", AsyncMock(return_value={"versions": []})
        ) as saves:

            async def post_save(guid, **command):
                return await client.post(
                    f"{API}/saves/{guid}", headers=user_headers, json=command
                )

            assert (await post_save(targets[1], action="status")).status_code == 404
            assert (await post_save(template.guid, action="backup")).status_code == 422
            for invalid in (
                {"action": "after_exit"},
                {"action": "status", "app": "different"},
                {"action": "backup", "owner": str(test_superuser.guid)},
                {"action": "settings", "automatic": True, "keep": 1},
                {"action": "settings", "automatic": 1, "keep": 10},
                {"action": "preview", "version": "../secret"},
                {"action": "restore", "version": "1" * 19, "revision": "0" * 64},
            ):
                assert (await post_save(targets[0], **invalid)).status_code == 422
            saves.assert_not_awaited()
            reply = await post_save(targets[0], action="status")
            assert (
                reply.status_code == 200
                and "no-store" in reply.headers["cache-control"]
            )
            _, owner, title_id, home, metadata, command = saves.await_args.args
            assert (owner, title_id, home) == (
                str(test_user.guid),
                targets[0],
                sent["app_id"],
            )
            assert command.action == "status"
            assert metadata == {
                "title": game.title,
                "steam_id": 321,
                "store": "steam",
            }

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
async def test_only_server_can_select_store_and_report_mount(client, admin_headers):
    profile = await publish(client, admin_headers, "steam")
    response = await client.put(
        f"{ADMIN}/{profile['guid']}",
        headers=admin_headers,
        json={"env": {"STREAMARR_LAUNCHER_BINDING": str(uuid4())}},
    )
    assert response.status_code == 422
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


def test_shared_wine_runner_keeps_distinct_profiles_and_reports():
    battle = launchers.BY_KEY["battlenet"]
    ea = launchers.BY_KEY["ea-app"]
    assert battle.runner == ea.runner == "wine"
    runner = ContainerProfile(
        guid=uuid4(),
        kind="wine",
        runtime_profile="gow-app",
        docker_image="mirror/streamarr-runner-wine:dev",
    )
    profile = ContainerProfile(
        guid=uuid4(),
        launcher=battle.key,
        enabled=True,
        name="store",
        state_scope="user",
        runtime_profile="gow-app",
        runner_guid=runner.guid,
        runner=runner,
        kind="launcher",
    )
    first = launchers.launch_environment({}, profile)
    runner.docker_image = "mirror/streamarr-runner-wine@sha256:" + "1" * 64
    assert launchers.launch_environment({}, profile) == first
    profile.launcher = ea.key
    second = launchers.launch_environment({}, profile)
    assert first["STREAMARR_LAUNCHER"] == battle.key
    assert second["STREAMARR_LAUNCHER"] == ea.key
    assert first["STREAMARR_LAUNCHER_BINDING"] != second["STREAMARR_LAUNCHER_BINDING"]
    assert not launchers.has_inventory(profile, battle)
    assert launchers.has_inventory(profile, ea)
    runner.kind = "linux"
    assert not launchers.has_inventory(profile, ea)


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
    (store,) = next(row["games"] for row in rows if row["launcher"] == "battlenet")
    assert not store["direct"]
    with patch(
        f"{ROUTE}.launch_session", AsyncMock(return_value={"session_id": "test"})
    ) as start:
        assert (
            await client.post(
                f"{API}/launch/{store['guid']}", headers=admin_headers, json={}
            )
        ).status_code == 404
        start.assert_not_awaited()


@pytest.fixture
async def games(db_session):
    from streamarr.modules.settings.services.store import SettingsService

    await SettingsService(db_session).set("permissions.game_launchers_enabled", True)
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
    assert presets.status_code == 200 and key in {r["launcher"] for r in presets.json()}
    assert all("docker_image" not in p for p in presets.json())
    current = (await client.get(LIB, headers=headers)).json()["allowed_launchers"]
    response = await client.put(
        LIB, headers=headers, json={"allowed_launchers": [*current, key]}
    )
    assert response.status_code == 200, response.text
    rows = (await client.get(ADMIN, headers=headers)).json()
    binding = next(row for row in rows if row["launcher"] == key)
    if overrides:
        saved = await client.put(
            f"{ADMIN}/{binding['guid']}", headers=headers, json=overrides
        )
        assert saved.status_code == 200, saved.text
        return saved.json()
    return binding


@pytest.mark.usefixtures("games")
async def test_profile_opt_in_and_discovery(client, admin_headers, db_session):
    direct = await client.post(
        ADMIN,
        headers=admin_headers,
        json={
            "name": "custom-game",
            "kind": "wine",
            "docker_image": "localhost/runner:dev",
        },
    )
    assert direct.status_code == 201
    initial = (await client.get(f"{API}/launchers", headers=admin_headers)).json()
    assert initial == []
    await publish(client, admin_headers, "battlenet")
    steam = await publish(client, admin_headers, "steam")
    rows = await client.get(f"{API}/launchers", headers=admin_headers)
    assert rows.headers["cache-control"] == "private, no-store"
    assert [row["title"] for row in rows.json() if row["available"]] == [
        "Steam",
        "Battle.net",
    ]
    assert all(
        set(row)
        == {
            "title",
            "launcher",
            "guid",
            "available",
            "games",
            "acknowledged",
            "library_sync",
        }
        for row in rows.json()
    )
    assert [row["library_sync"] for row in rows.json()] == [True, False]
    assert not any(row["acknowledged"] for row in rows.json())
    settings = "/api/users/me/gaming-preferences"
    confirmed = await client.put(
        settings, headers=admin_headers, json={"launcher_acknowledgements": ["steam"]}
    )
    assert confirmed.status_code == 200
    updated = await client.put(
        settings, headers=admin_headers, json={"mouse_speed": 1.5}
    )
    assert updated.json()["launcher_acknowledgements"] == ["steam"]
    again = await client.get(f"{API}/launchers", headers=admin_headers)
    assert [row["acknowledged"] for row in again.json()] == [True, False]
    assert (
        await client.put(
            settings,
            headers=admin_headers,
            json={"launcher_acknowledgements": ["unknown"]},
        )
    ).status_code == 422
    target = rows.json()[0]["guid"]
    for params in ({}, {"game_platform": "pc"}):
        available = await client.get(
            f"/api/media/{target}/availability", headers=admin_headers, params=params
        )
        assert available.status_code == 200
        assert available.json()["status"] == "available"
        assert available.json()["target_guid"] == target
        assert available.json()["download_status"] is None
    wrong_platform = await client.get(
        f"/api/media/{target}/availability?game_platform=ps5", headers=admin_headers
    )
    assert wrong_platform.status_code == 422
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
    saved = await client.put(
        url, headers=admin_headers, json={"env": {"GAME_ARGS": ""}}
    )
    assert saved.json()["launcher"] == "steam"
    removed = await client.put(
        LIB, headers=admin_headers, json={"allowed_launchers": ["battlenet"]}
    )
    assert removed.json()["allowed_launchers"] == ["battlenet"]
    assert not (await client.get(url, headers=admin_headers)).json()["enabled"]
    assert (
        await client.get(f"/api/media/{target}", headers=admin_headers)
    ).status_code == 404
    assert (
        await client.post(f"{API}/launch/{target}", headers=admin_headers, json={})
    ).status_code == 404


async def test_launcher_access_is_enforced_everywhere(
    client, games, admin_headers, user_headers, test_user, db_session
):
    await publish(client, admin_headers, "epic")
    target = str(launchers.BY_KEY["epic"].guid)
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
    for path in (
        f"{API}/platforms/{target}",
        f"/api/media/{target}",
        f"/api/media/{target}/availability",
    ):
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
        assert len(rows.json()) == (1 if expected else 0)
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
    for enabled in (False, True):
        reply = await client.put(
            "/api/settings/permissions",
            headers=admin_headers,
            json={"game_launchers_enabled": enabled},
        )
        assert reply.status_code == 200
        await allowed(enabled)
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
    assert "LUTRIS_ARGS" not in sent["app_env"]
    assert profile["runner_guid"]
    assert "streamarr-runner-" + launchers.BY_KEY[key].runner in sent["docker_image"]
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
    ).status_code == 422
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
        assert profile["enabled"]
        saved = await client.put(
            LIB, headers=admin_headers, json={"allowed_launchers": []}
        )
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


@pytest.mark.usefixtures("games")
async def test_game_library_offerings_are_admin_only_and_persist(
    client, admin_headers, user_headers
):
    picks = {
        "allowed_platforms": ["pc", "n64"],
        "allowed_launchers": ["battlenet", "ea-app", "itchio", "steam"],
    }
    assert (await client.put(LIB, headers=user_headers, json=picks)).status_code == 403
    response = await client.put(LIB, headers=admin_headers, json=picks)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["allowed_launchers"] == picks["allowed_launchers"]
    assert data["allowed_platforms"] == picks["allowed_platforms"]
    supported = {row["slug"] for row in data["game_platforms"]}
    assert {"pc", "switch", "nes", "n64", "ps5"} <= supported
    assert len(supported) == len(data["game_platforms"])
    for invalid in (
        {"allowed_platforms": ["unlisted"], "allowed_launchers": []},
        {"allowed_platforms": ["pc"], "allowed_launchers": ["new-launcher"]},
        {"allowed_launchers": ["retroarch"]},
    ):
        result = await client.put(LIB, headers=admin_headers, json=invalid)
        assert result.status_code == 422
    assert (await client.get(LIB, headers=admin_headers)).json() == data
    other = await client.put(
        "/api/libraries/books/config", headers=admin_headers, json=picks
    )
    assert other.status_code == 422
    rows = (await client.get(ADMIN, headers=admin_headers)).json()
    stores = {row["launcher"]: row for row in rows if row["launcher"]}
    assert set(stores) == set(picks["allowed_launchers"])
    assert stores["battlenet"]["runner_guid"] == stores["ea-app"]["runner_guid"]
    assert stores["itchio"]["runner_guid"] == stores["steam"]["runner_guid"]
    assert stores["itchio"]["runner_guid"] != stores["battlenet"]["runner_guid"]
    assert {row["state_scope"] for row in stores.values()} == {"user"}

    target = str(launchers.BY_KEY["steam"].guid)
    list_url = f"{API}/launchers"
    assert len((await client.get(list_url, headers=admin_headers)).json()) == 4
    disabled = await client.put(
        LIB, headers=admin_headers, json={"allowed_platforms": ["n64"]}
    )
    assert disabled.json()["allowed_launchers"] == picks["allowed_launchers"]
    assert (await client.get(list_url, headers=admin_headers)).json() == []
    with patch(f"{ROUTE}.launch_session") as launch:
        assert (
            await client.post(f"{API}/launch/{target}", headers=admin_headers, json={})
        ).status_code == 404
        launch.assert_not_called()
    await client.put(LIB, headers=admin_headers, json={"allowed_platforms": []})
    assert len((await client.get(list_url, headers=admin_headers)).json()) == 4

    await client.put(LIB, headers=admin_headers, json={"allowed_launchers": []})
    assert (await client.get(list_url, headers=admin_headers)).json() == []
    again = await publish(client, admin_headers, "battlenet")
    assert again["guid"] == stores["battlenet"]["guid"]
    assert again["runner_guid"] == stores["battlenet"]["runner_guid"]


@pytest.mark.usefixtures("games")
async def test_wine_runner_launcher_and_game_share_the_selected_build(
    client, admin_headers, db_session
):
    from streamarr.integrations.launchers import wine
    from streamarr.modules.gaming.services import container_profiles as cp

    profile = await publish(client, admin_headers, "battlenet")
    parent = f"{ADMIN}/{profile['runner_guid']}"
    store = f"{ADMIN}/{profile['guid']}"
    key = "STREAMARR_WINE_VERSION"
    slot = "STREAMARR_RUNTIME_PACKAGE"
    for url in (parent, store):
        unknown = await client.put(
            url, headers=admin_headers, json={"env": {key: "latest"}}
        )
        assert unknown.status_code == 422
    update = await client.put(
        parent, headers=admin_headers, json={"env": {key: "11.23"}}
    )
    assert update.status_code == 200
    assert update.json()["manifest"]["wine_versions"] == list(wine.VERSIONS)
    target = str(launchers.BY_KEY["battlenet"].guid)
    with patch(
        f"{ROUTE}.launch_session", AsyncMock(return_value={"session_id": "test"})
    ) as start:
        result = await client.post(
            f"{API}/launch/{target}", headers=admin_headers, json={}
        )
        assert result.status_code == 200, result.text
        env = start.await_args.kwargs["app_env"]
        assert env[slot] == wine.BUILDS["11.23"].sha256
        assert env["STREAMARR_LAUNCHER"] == "battlenet"
    update = await client.put(
        store, headers=admin_headers, json={"env": {key: "11.16-staging"}}
    )
    assert update.status_code == 200
    for env, expected in (
        ({}, "11.16-staging"),
        ({key: "11.23"}, "11.23"),
        ({key: wine.BUNDLED}, None),
    ):
        title = MediaItem(
            guid=uuid4(),
            title="Demo",
            media_type="GAMES",
            extra_data={"coordinator": {"profile": profile["guid"], "env": env}},
        )
        config = await cp.resolve_launch_config(db_session, title)
        merged = launchers.launch_environment(
            config["app_env"], config["launcher_binding"]
        )
        prepared = await runner_packages.prepare(config, merged)
        assert prepared.get(key) == expected
        assert prepared.get(slot) == (
            wine.BUILDS[expected].sha256 if expected else None
        )


@pytest.mark.usefixtures("games")
async def test_store_rejects_incompatible_runner_and_inherits_tuning(
    client, admin_headers, db_session, monkeypatch
):
    from streamarr.modules.gaming.services import container_profiles as cp

    linux = await publish(client, admin_headers, "steam")
    wine = await publish(client, admin_headers, "battlenet")
    store = f"{ADMIN}/{wine['guid']}"
    wrong = await client.put(
        store, headers=admin_headers, json={"runner_guid": linux["runner_guid"]}
    )
    assert wrong.status_code == 422
    for changes in (
        {"docker_image": "localhost/runner:dev"},
        {"runner_guid": wine["guid"]},
    ):
        assert (
            await client.put(store, headers=admin_headers, json=changes)
        ).status_code == 422
    pinned = f"example.org/games/streamarr-runner-wine:dev@sha256:{'a' * 64}"
    monkeypatch.setenv("STREAMARR_WINE_IMAGE", pinned)
    assert (await client.get(store, headers=admin_headers)).json()[
        "docker_image"
    ] == pinned
    custom = await client.post(
        ADMIN,
        headers=admin_headers,
        json={
            "name": "wine-alt",
            "kind": "wine",
            "docker_image": "localhost/wine:alt",
            "env": {"FROM_RUNNER": "yes", "LEVEL": "0", "VERSION": "1"},
        },
    )
    runner = custom.json()
    response = await client.put(
        store,
        headers=admin_headers,
        json={
            "runner_guid": runner["guid"],
            "env": {"FROM_STORE": "yes", "LEVEL": "2", "VERSION": "2"},
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["docker_image"] == runner["docker_image"]
    title = MediaItem(
        guid=uuid4(),
        title="Demo",
        media_type="GAMES",
        extra_data={"coordinator": {"profile": wine["guid"], "env": {"LEVEL": "3"}}},
    )
    resolved = await cp.resolve_launch_config(db_session, title)
    assert resolved["app_env"] == {
        "FROM_RUNNER": "yes",
        "FROM_STORE": "yes",
        "VERSION": "2",
        "LEVEL": "3",
    }
    assert resolved["state_scope"] == "user"
    assert resolved["profile_name"] == wine["name"]
    assert resolved["launcher_binding"].launcher == "battlenet"
    assert resolved["docker_image"] == runner["docker_image"]
    runner_url = f"{ADMIN}/{runner['guid']}"
    assert (await client.delete(runner_url, headers=admin_headers)).status_code == 409
    assert (
        await client.put(runner_url, headers=admin_headers, json={"kind": "linux"})
    ).status_code == 409
    title.extra_data["coordinator"]["docker_image"] = "localhost/other:dev"
    with pytest.raises(cp.EmulatorSetupError, match="configured runner"):
        await cp.resolve_launch_config(db_session, title)
    del title.extra_data["coordinator"]["docker_image"]
    await client.put(LIB, headers=admin_headers, json={"allowed_launchers": []})
    with pytest.raises(cp.EmulatorSetupError, match="disabled"):
        await cp.resolve_launch_config(db_session, title)
    again = await publish(client, admin_headers, "battlenet")
    assert again["runner_guid"] == runner["guid"]
    assert again["env"]["VERSION"] == "2"


@pytest.mark.usefixtures("games")
async def test_runner_toggle_keeps_its_bindings_and_blocks_starts(
    client, admin_headers, db_session
):
    from streamarr.modules.gaming.services import container_profiles as cp

    steam = await publish(client, admin_headers, "steam")
    binding_url = f"{ADMIN}/{steam['guid']}"
    url = f"{ADMIN}/{steam['runner_guid']}"
    before = await client.get(url, headers=admin_headers)
    assert before.json()["manifest"]["platforms"] == ["pc"]
    assert before.json()["enabled"]
    assert (
        await client.put(binding_url, headers=admin_headers, json={"enabled": False})
    ).status_code == 422
    assert (
        await client.put(url, headers=admin_headers, json={"save_folders": ["saves"]})
    ).status_code == 422
    response = await client.put(url, headers=admin_headers, json={"enabled": False})
    assert response.status_code == 200 and not response.json()["available"]
    store = (await client.get(binding_url, headers=admin_headers)).json()
    assert store["enabled"] and not store["available"]
    assert "steam" not in await launchers.active_profiles(db_session)
    media = MediaItem(
        guid=uuid4(),
        title="Game",
        extra_data={"coordinator": {"profile": store["name"]}},
    )
    with pytest.raises(cp.EmulatorSetupError, match="disabled"):
        await cp.resolve_launch_config(db_session, media)
    await client.put(url, headers=admin_headers, json={"enabled": True})
    assert (await client.get(binding_url, headers=admin_headers)).json()["available"]
    assert (
        str((await launchers.active_profiles(db_session))["steam"].guid)
        == steam["guid"]
    )


async def test_custom_runner_platforms_and_private_folders(
    client, admin_headers, db_session
):
    from streamarr.modules.gaming.services import container_profiles as cp

    body = {
        "name": "My runner",
        "kind": "custom",
        "docker_image": "localhost/custom:example",
        "platforms": ["pc"],
        "save_folders": ["data/saves", "Saved Games"],
    }
    for changes in (
        {"platforms": ["unknown"]},
        {"save_folders": ["../saves"]},
        {"save_folders": [".wine"]},
        {"state_scope": "user"},
        {"save_folders": ["/home/retro/saves"]},
    ):
        assert (
            await client.post(ADMIN, headers=admin_headers, json=body | changes)
        ).status_code == 422
    created = await client.post(ADMIN, headers=admin_headers, json=body)
    assert created.status_code == 201
    profile = created.json()
    assert profile["manifest"]["save_folders"] == body["save_folders"]
    media = MediaItem(
        guid=uuid4(),
        title="Local game",
        extra_data={"coordinator": {"profile": body["name"]}},
    )
    assert (await cp.resolve_launch_config(db_session, media))["save_storage"][
        "folders"
    ] == body["save_folders"]
    url = f"{ADMIN}/{profile['guid']}"
    assert (
        await client.put(url, headers=admin_headers, json={"state_scope": "user"})
    ).status_code == 422
    updated = await client.put(url, headers=admin_headers, json={"platforms": ["n64"]})
    assert updated.json()["manifest"]["platforms"] == ["n64"]
    with pytest.raises(cp.EmulatorSetupError, match="platform"):
        await cp.resolve_launch_config(db_session, media)


@pytest.mark.parametrize("key", ["epic", "gog", "amazon"])
@pytest.mark.usefixtures("games")
async def test_direct_store_reuses_private_profile_and_rechecks_installation(
    client,
    admin_headers,
    user_headers,
    test_superuser,
    db_session,
    tmp_path,
    monkeypatch,
    key,
):
    monkeypatch.setenv("COORDINATOR_STATE_DIR", str(tmp_path))
    await publish(client, admin_headers, key)
    template = launchers.BY_KEY[key]
    profile = await db_session.scalar(
        select(ContainerProfile).where(ContainerProfile.launcher == key)
    )
    binding = launchers.binding_id(profile, template)
    game = Installation(key, "572", "Local fixture")
    folder = (
        tmp_path
        / "apps_state"
        / ".launcher_inventory"
        / str(test_superuser.guid)
        / str(binding)
    )
    folder.mkdir(parents=True)
    write_report(folder, encode(template, [game]))
    row = (await client.get(f"{API}/launchers", headers=admin_headers)).json()[0]
    [entry] = row["games"]
    assert entry["direct"]
    url = f"{API}/launch/{entry['guid']}"
    with patch(
        f"{ROUTE}.launch_session", AsyncMock(return_value={"session_id": "test"})
    ) as start:
        assert (await client.post(url, headers=user_headers, json={})).status_code in {
            403,
            404,
        }
        write_report(folder, encode(template, []))
        assert (
            await client.post(url, headers=admin_headers, json={})
        ).status_code == 404
        start.assert_not_awaited()
        write_report(folder, encode(template, [game]))
        launched = await client.post(url, headers=admin_headers, json={})
        assert launched.status_code == 200, launched.text
        sent = start.await_args.kwargs
        assert sent["app_id"] == f"{test_superuser.guid}-{profile.name}"
        assert sent["app_env"]["STREAMARR_LAUNCHER"] == key
        assert sent["app_env"]["STREAMARR_STORE_GAME"] == "572"
        assert sent["app_env"]["STREAMARR_LAUNCHER_BINDING"] == str(binding)
        assert (
            sent["app_env"]["STREAMARR_RUNNER_PACKAGE"]
            == runner_packages.INSTALLERS[key].sha256
        )
        assert "runner-wine" in sent["docker_image"]
        assert (
            await db_session.scalar(
                select(MediaItem).where(MediaItem.title == game.title)
            )
            is None
        )


@pytest.mark.usefixtures("games")
async def test_runner_preparation_does_not_consume_a_slot_or_start_twice(
    client, admin_headers, monkeypatch
):
    import asyncio

    await publish(client, admin_headers, "steam")
    url = f"{API}/launch/{launchers.BY_KEY['steam'].guid}"
    release = asyncio.Event()
    calls = []

    async def slow_prepare(spec):
        calls.append(spec)
        await release.wait()
        return runner_packages.package_key(spec)

    monkeypatch.setattr(runner_packages, "_WAIT_SECONDS", 0.02)
    monkeypatch.setattr(runner_packages, "_pending", {})
    fake = Mock(wraps=asyncio)
    fake.to_thread = lambda _, spec: slow_prepare(spec)
    monkeypatch.setattr(runner_packages, "asyncio", fake)
    with patch(
        f"{ROUTE}.launch_session", AsyncMock(return_value={"session_id": "demo"})
    ) as start:
        with patch(f"{ROUTE}._reserve_game_slot") as slot:
            for _ in range(2):
                response = await client.post(url, headers=admin_headers, json={})
                assert response.status_code == 202
                assert response.json() == {"status": "preparing_runner"}
                assert response.headers["retry-after"] == "7"
            assert len(calls) == 1
            slot.assert_not_called()
            start.assert_not_awaited()
        release.set()
        result = await client.post(url, headers=admin_headers, json={})
        assert result.status_code == 200
        assert len(calls) == 1
        start.assert_awaited_once()


LIBRARIES = API + "/store-libraries"


@pytest.mark.usefixtures("games")
async def test_personal_library_opt_in_and_disconnection(
    client, admin_headers, user_headers, test_user, db_session, tmp_path, monkeypatch
):
    from streamarr.integrations.launchers import agent
    from streamarr.modules.gaming.models.installations import GameBuild, StoreLibrary
    from streamarr.modules.gaming.services import store_libraries
    from streamarr.modules.media.models.media import MediaType

    monkeypatch.setenv("COORDINATOR_STATE_DIR", str(tmp_path))
    await publish(client, admin_headers, "gog")
    api = LIBRARIES + "/gog"
    shared = LIBRARIES + "/shared/" + str(test_user.guid)
    result = await client.post(api + "/refresh", headers=user_headers, json={})
    assert result.status_code == 404
    await client.put(
        f"/api/users/{test_user.guid}/permission-overrides",
        headers=admin_headers,
        json={"game_launchers_enabled": True},
    )
    profile = (await launchers.active_profiles(db_session))["gog"]
    assert not await store_libraries.launcher_export(
        db_session, test_user.guid, profile
    )
    assert (
        await client.post(api + "/refresh", headers=user_headers, json={})
    ).json() == {"status": "pending"}
    row = await db_session.get(StoreLibrary, (test_user.guid, "gog"))
    outbox = (
        tmp_path
        / "apps_state"
        / ".launcher_inventory"
        / str(test_user.guid)
        / str(row.binding)
    )
    outbox.mkdir(parents=True)
    monkeypatch.setattr(agent, "OUTBOX", outbox)
    monkeypatch.setenv("STREAMARR_LAUNCHER_REVOKE", "")
    monkeypatch.setenv("STREAMARR_LAUNCHER_BINDING", str(row.binding))
    launcher = launchers.BY_KEY["gog"]
    private = Installation("gog", "12", "Same title")
    local = Installation("gog", "99", "Only on disk")
    write_report(outbox, encode(launcher, [local]))
    agent.report_library("gog", [private])
    assert not (outbox / "library.json").exists()
    env = await store_libraries.launcher_export(db_session, test_user.guid, profile)
    monkeypatch.setenv("STREAMARR_LAUNCHER_SYNC", env["STREAMARR_LAUNCHER_SYNC"])
    agent.report_library("gog", [private])
    assert await store_libraries.collect_pending(db_session) == 1
    assert await store_libraries.collect_pending(db_session) == 0
    await db_session.refresh(row)
    assert row.status == "ready" and not row.host
    exported = launchers.launch_environment(env, profile)
    await store_libraries.remember_host(
        db_session, test_user.guid, exported, "runner-a"
    )
    await db_session.refresh(row)
    assert row.host == "runner-a"
    spoofed = {**exported, "STREAMARR_LAUNCHER_BINDING": str(uuid4())}
    await store_libraries.remember_host(db_session, test_user.guid, spoofed, "wrong")
    await db_session.refresh(row)
    assert row.host == "runner-a"
    watch = await store_libraries.launcher_export(db_session, test_user.guid, profile)
    assert watch == {"STREAMARR_LAUNCHER_REVOKE": str(row.sync_id)}
    item = MediaItem(
        title="Same title",
        media_type=MediaType.GAMES,
        extra_data={"coordinator": {"profile": "kept"}},
    )
    db_session.add(item)
    await db_session.flush()
    for source, ref in [("gog", "12"), ("gog", "13"), ("epic", "12")]:
        db_session.add(
            GameBuild(
                game_guid=item.guid,
                source=source,
                product=ref,
                edition="Gold",
                release=source + ref,
                fingerprint=str(uuid4()),
                source_path="/unused",
                source_title="Test",
                manifest={},
                phase="published",
                host="runner-b",
            )
        )
    await db_session.commit()
    assert (await client.get(shared, headers=user_headers)).status_code == 403
    assert (await client.get(shared, headers=admin_headers)).json() == []
    assert (await client.get(LIBRARIES, headers=admin_headers)).json()[0]["games"] == []
    view = (await client.get(LIBRARIES, headers=user_headers)).json()[0]
    installed, owned = view["games"]
    assert installed["installed"] and installed["access"] == "unknown"
    assert not owned["installed"] and owned["access"] == "owned"
    assert "target" not in owned and len(owned["builds"]) == 1
    assert owned["builds"][0]["release"] == "gog12"
    assert (
        await client.put(
            api + "/sharing",
            headers=user_headers,
            json={"share_with_admin": True, "revision": view["revision"]},
        )
    ).status_code == 200
    shown = (await client.get(shared, headers=admin_headers)).json()
    assert len(shown) == 1 and shown[0]["games"][1]["builds"][0]["host"] == "runner-b"
    assert shown[0]["host"] == "runner-a"
    assert "revision" not in shown[0]
    assert "target" not in shown[0]["games"][0]
    # A new private launch may only revoke. Never expose a different account
    # after signing out, even between request collection cycles.
    monkeypatch.delenv("STREAMARR_LAUNCHER_SYNC", raising=False)
    monkeypatch.setenv("STREAMARR_LAUNCHER_REVOKE", str(row.sync_id))
    agent.report_library("gog", [], status="signed_out")
    agent.report_library("gog", [local])
    assert await store_libraries.logout_event(row)
    assert (await client.get(shared, headers=admin_headers)).json() == []
    view = (await client.get(LIBRARIES, headers=user_headers)).json()[0]
    assert view["status"] == "signed_out" and not view["share_with_admin"]
    assert [g["ref"] for g in view["games"]] == ["99"]
    assert (
        await client.put(
            api + "/sharing",
            headers=user_headers,
            json={"share_with_admin": True, "revision": view["revision"]},
        )
    ).status_code == 409
    assert (
        await client.post(api + "/refresh", headers=user_headers, json={})
    ).status_code == 200
    await db_session.refresh(row)
    monkeypatch.setenv("STREAMARR_LAUNCHER_SYNC", str(row.sync_id))
    agent.report_library("gog", [private], new_login=True)
    assert await store_libraries.collect_pending(db_session) == 1
    assert (await client.post(api + "/refresh", headers=user_headers, json={})).json()[
        "status"
    ] == "pending"
    assert (await client.post(api + "/collect", headers=user_headers)).json()[
        "status"
    ] == "pending"
    await db_session.refresh(row)
    monkeypatch.setenv("STREAMARR_LAUNCHER_SYNC", str(row.sync_id))
    agent.report_library("gog", [], status="unavailable")
    assert (await client.post(api + "/collect", headers=user_headers)).json()[
        "status"
    ] == "unavailable"
    games = (await client.get(LIBRARIES, headers=user_headers)).json()[0]["games"]
    assert len(games) == 2 and all(g["access"] == "unknown" for g in games)
    await db_session.refresh(item)
    assert item.extra_data == {"coordinator": {"profile": "kept"}}
    assert (await client.delete(api, headers=user_headers)).status_code == 204
    assert (await client.get(shared, headers=admin_headers)).json() == []
    assert (await client.get(LIBRARIES, headers=user_headers)).json()[0]["games"] == []
    assert (outbox / "games.json").is_file()


@pytest.mark.usefixtures("games")
async def test_steam_private_empty_and_partial_libraries(
    client, admin_headers, db_session, test_superuser, monkeypatch, caplog
):
    import secrets

    import httpx

    from streamarr.modules.gaming.models.installations import StoreLibrary
    from streamarr.modules.gaming.services import store_libraries

    await publish(client, admin_headers, "steam")
    credential = secrets.token_hex(16)
    payload = {"steam_id": "76561199000000001", "key": credential}
    endpoint = LIBRARIES + "/steam/refresh"
    games = [
        {"appid": 100, "name": "First"},
        {"appid": 200, "name": "Second", "is_family_shared": True},
    ]
    responses = [
        {"game_count": 2, "games": games},
        {},
        {"game_count": 2, "games": games[:1]},
    ]

    async def data(request):
        assert request.headers["x-webapi-key"] == credential and credential not in str(
            request.url
        )
        return httpx.Response(200, json={"response": responses.pop(0)})

    monkeypatch.setattr(
        store_libraries,
        "make_async_client",
        lambda **kw: httpx.AsyncClient(transport=httpx.MockTransport(data), **kw),
    )
    invalid = await client.post(
        endpoint, headers=admin_headers, json={**payload, "extra": "x"}
    )
    assert invalid.status_code == 422 and credential not in invalid.text
    for status, access in [
        ("ready", ["owned", "shared"]),
        ("private", ["unknown", "unknown"]),
        ("partial", ["owned", "unknown"]),
    ]:
        result = await client.post(endpoint, headers=admin_headers, json=payload)
        assert result.json()["status"] == status
        view = await client.get(LIBRARIES, headers=admin_headers)
        assert credential not in view.text and payload["steam_id"] not in view.text
        assert [x["access"] for x in view.json()[0]["games"]] == access
    row = await db_session.get(StoreLibrary, (test_superuser.guid, "steam"))
    assert credential not in str(row.games) and credential not in caplog.text
    consent = LIBRARIES + "/steam/sharing"
    old_consent = {"share_with_admin": True, "revision": view.json()[0]["revision"]}
    assert (
        await client.put(consent, headers=admin_headers, json=old_consent)
    ).status_code == 200
    from datetime import timedelta

    await db_session.refresh(row)
    row.refreshed_at -= timedelta(days=2)
    await db_session.commit()
    view = (await client.get(LIBRARIES, headers=admin_headers)).json()[0]
    assert view["status"] == "stale"
    assert all(g["access"] == "unknown" for g in view["games"])
    # Partial sync for another account must never retain titles or consent.
    responses.append({"game_count": 2, "games": games[1:]})
    replacement = {**payload, "steam_id": "76561199000000002"}
    assert (
        await client.post(endpoint, headers=admin_headers, json=replacement)
    ).status_code == 200
    view = (await client.get(LIBRARIES, headers=admin_headers)).json()[0]
    assert not view["share_with_admin"] and [g["ref"] for g in view["games"]] == ["200"]
    assert (
        await client.put(consent, headers=admin_headers, json=old_consent)
    ).status_code == 409
    # A disconnected library was deleted, not incremented. An in-flight
    # consent from before the disconnect must still fail on reconnection.
    stale_consent = {**old_consent, "revision": view["revision"]}
    assert (
        await client.delete(LIBRARIES + "/steam", headers=admin_headers)
    ).status_code == 204
    responses.append({"game_count": 2, "games": games})
    assert (
        await client.post(endpoint, headers=admin_headers, json=payload)
    ).status_code == 200
    assert (
        await client.put(consent, headers=admin_headers, json=stale_consent)
    ).status_code == 409
    current = (await client.get(LIBRARIES, headers=admin_headers)).json()[0]
    assert not current["share_with_admin"]
    assert (
        await client.put(
            consent,
            headers=admin_headers,
            json={**old_consent, "revision": current["revision"]},
        )
    ).status_code == 200
    assert (
        await client.put(
            consent, headers=admin_headers, json={"share_with_admin": False}
        )
    ).status_code == 200


@pytest.mark.usefixtures("games")
async def test_direct_libraries_remain_separate_across_refresh_and_late_logout(
    client, admin_headers, db_session, tmp_path, test_superuser, monkeypatch
):
    """Exercise all three store client parsers and the runner's actual report path."""
    from contextlib import nullcontext

    from streamarr.integrations.launchers import agent, store, store_client
    from streamarr.modules.gaming.services import store_libraries

    monkeypatch.setenv("COORDINATOR_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(store, "progress_dialog", lambda _: nullcontext())
    monkeypatch.setattr(store, "choose", lambda *_: ("exit", None))
    title = "Same game, same number"
    product = {"title": title, "id": "123"}
    shared = LIBRARIES + "/shared/" + str(test_superuser.guid)
    endpoints = ["amazon", "epic", "gog"]
    for key in endpoints:
        await publish(client, admin_headers, key)

    profiles = await launchers.active_profiles(db_session)
    for key in endpoints:
        profile = profiles[key]
        (tmp_path / key).mkdir()
        runner = store_client.Store(
            launchers.BY_KEY[key], tmp_path / key, tmp_path / "fixture"
        )
        monkeypatch.setattr(runner, "signed_in", lambda: True)
        if key == "amazon":
            commands = {
                ("library", "sync"): None,
                ("library", "list", "--json"): [{"product": product}],
            }
        elif key == "epic":
            commands = {
                ("list-games", "--json"): [{"app_title": title, "app_name": "123"}]
            }
        else:
            commands = {("auth",): {"access_token": "synthetic"}}
            monkeypatch.setattr(store_client, "_gog_products", lambda _: [product])
        monkeypatch.setattr(
            runner, "_run", lambda *args, _commands=commands, **_kwargs: _commands[args]
        )
        endpoint = LIBRARIES + "/" + key
        binding = launchers.binding_id(profile, runner.launcher)
        outbox = (
            tmp_path
            / "apps_state"
            / ".launcher_inventory"
            / str(test_superuser.guid)
            / str(binding)
        )
        outbox.mkdir(parents=True)
        monkeypatch.setattr(agent, "OUTBOX", outbox)
        monkeypatch.setenv("STREAMARR_LAUNCHER_BINDING", str(binding))
        for _ in range(2):
            assert (
                await client.post(endpoint + "/refresh", headers=admin_headers, json={})
            ).json() == {"status": "pending"}
            env = await store_libraries.launcher_export(
                db_session, test_superuser.guid, profile
            )
            monkeypatch.setenv(
                "STREAMARR_LAUNCHER_SYNC", env["STREAMARR_LAUNCHER_SYNC"]
            )
            store._browse(runner)
            assert "synthetic" not in (outbox / "library.json").read_text()
            assert await store_libraries.collect_pending(db_session) == 1
    rows = (await client.get(LIBRARIES, headers=admin_headers)).json()
    assert [row["store"] for row in rows] == endpoints
    for row in rows:
        assert row["games"] == [
            {
                "ref": "123",
                "title": title,
                "access": "owned",
                "installed": None,
                "builds": [],
            }
        ]
    assert (await client.get(shared, headers=admin_headers)).json() == []
    assert (
        await client.put(
            endpoint + "/sharing",
            headers=admin_headers,
            json={"share_with_admin": True, "revision": rows[-1]["revision"]},
        )
    ).status_code == 200
    assert [
        r["store"] for r in (await client.get(shared, headers=admin_headers)).json()
    ] == ["gog"]
    # Leave an older launcher open. Its logout after the next refresh was
    # requested must still invalidate the previous user's sharing consent.
    assert (
        await client.post(endpoint + "/refresh", headers=admin_headers, json={})
    ).status_code == 200
    agent.report_library("gog", [], status="signed_out")
    env = await store_libraries.launcher_export(
        db_session, test_superuser.guid, profile
    )
    assert (await client.get(shared, headers=admin_headers)).json() == []
    monkeypatch.setenv("STREAMARR_LAUNCHER_SYNC", env["STREAMARR_LAUNCHER_SYNC"])
    agent.report_library("gog", [Installation("gog", "65", "New login")])
    assert await store_libraries.collect_pending(db_session) == 1
    rows = (await client.get(LIBRARIES, headers=admin_headers)).json()
    assert [g["ref"] for row in rows for g in row["games"]] == ["123", "123", "65"]
    assert (await client.get(shared, headers=admin_headers)).json() == []


def test_ambiguous_steam_products_and_invalid_family_flags_cannot_confer_access():
    from streamarr.modules.gaming.services import store_libraries

    first = {"appid": 101, "name": "First"}
    games = [
        first,
        {**first, "is_family_shared": True},
        first,
        {"appid": 102, "name": "Second", "is_family_shared": "false"},
        {"appid": 103, "name": "Other", "is_family_shared": False},
    ]
    status, titles = store_libraries._steam_entries(
        {"response": {"game_count": len(games), "games": games}}
    )
    assert status == "partial"
    assert {row["ref"]: row["access"] for row in titles} == {
        "101": "unknown",
        "102": "unknown",
        "103": "owned",
    }
    assert store_libraries._steam_entries(
        {"response": {"game_count": -1, "games": games}}
    ) == ("unavailable", [])
