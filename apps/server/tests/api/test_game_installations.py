"""Synthetic PC packages through the real routes, worker and access checks."""

import json
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

from sqlalchemy import select

from streamarr.modules.gaming.models.installations import BuildSeat, GameBuild
from streamarr.modules.gaming.services import coordinator
from streamarr.modules.gaming.services.installs import (
    queue,
    storage,
    worker,
)
from tests.gaming.fixtures.build_api import (
    API,
    DRAFT,
    LIVE,
    PIN,
    PLAN,
    SETUP,
)
from tests.gaming.fixtures.build_api import installation_flow as installation_flow


async def test_user_has_no_admin_or_other_account_controls(flow, user_headers):
    job = await flow.begin()
    assert job["phase"] == "waiting"
    assert (await flow.client.get(API + "/options", headers=flow.headers)).json()[
        "runners"
    ]
    for method, suffix in (
        ("GET", ""),
        ("GET", "/options"),
        ("POST", ""),
        ("GET", f"/{flow.guid}"),
        ("GET", f"/{flow.guid}/files"),
        ("POST", f"/{flow.guid}/session"),
        ("POST", f"/{flow.guid}/suggest"),
        ("PUT", f"/{flow.guid}/automatic"),
        ("GET", f"/{flow.guid}/screen"),
        ("POST", f"/{flow.guid}/actions"),
    ):
        denied = await flow.client.request(
            method,
            API + suffix,
            headers=user_headers,
            json={**flow.version, "action": "publish", "confirmed": True},
        )
        assert denied.status_code == 403, (suffix, denied.text)
    public = await flow.client.get(
        f"/api/media/{job['game']}/availability", headers=user_headers
    )
    assert public.json()["status"] == "setup_required"
    assert public.json()["installation"] == {"state": "waiting"}
    inventory = await flow.client.get(flow.url + "/files", headers=flow.headers)
    assert (
        inventory.json()["total"] == 2
        and str(flow.package.folder) not in inventory.text
    )
    index = await flow.client.get(API, headers=flow.headers)
    assert index.json()["items"][0]["id"] == job["id"]
    assert str(flow.package.folder) not in index.text
    assert (await flow.begin())["id"] == job["id"]


async def test_fresh_checks_required_and_playable_by_two_accounts(flow, user_headers):
    job = await flow.begin()
    stale = flow.version.copy()
    assert await flow.action("stage", plan=PLAN) == "staging"
    assert await flow.action("cancel", 409, **stale) == "phase_changed"
    assert await flow.run() == "draft"
    assert await flow.action("publish", 409, sharing={}) == "phase_changed"
    assert await flow.action("test", draft=DRAFT) == "testing"
    flow.package.live.return_value = {**LIVE, "viewed": False, "peers": 0}
    assert await flow.action("confirm_test", 409) == "test_incomplete"
    flow.package.live.return_value = LIVE
    assert await flow.action("reject_test") == "draft"
    assert flow.details["plan"]["runner_pin"] == PIN
    await flow.check()
    assert flow.package.start.await_args.kwargs["build"]["runner_pin"] == PIN
    assert await flow.action("publish", sharing={"seats": 2}) == "published"
    assert flow.package.game.extra_data.get("custom") == "preserved"
    forged = await flow.client.patch(
        f"/api/media/{job['game']}",
        headers=flow.headers,
        json={"extra_data": {"coordinator": {"profile": "wine"}}},
    )
    assert forged.status_code == 409
    url = f"/api/coordinator/launch/{job['game']}"
    for headers in [flow.headers, user_headers]:
        play = await flow.client.post(url, headers=headers, json={})
        assert play.status_code == 200, play.text
    starts = [a.kwargs for a in flow.package.start.await_args_list[-2:]]
    assert starts[0]["app_id"] != starts[1]["app_id"]
    assert (
        starts[0]["build"]
        == starts[1]["build"]
        == {
            "attempt": job["attempt"],
            "phase": "play",
            "stamp": flow.details["result"],
            "runner_pin": PIN,
        }
    )
    assert (
        await flow.client.post(url, headers=user_headers, json={})
    ).status_code == 409
    assert await flow.action("uninstall", 409) == "build_busy"
    player = f"{API}/games/{job['game']}"
    assert (
        await flow.client.get(
            f"/api/media/{job['game']}/availability", headers=user_headers
        )
    ).json()["installation"]["restriction"] == "no_build_seat"
    assert (
        await flow.client.post(player + "/reset-mods", headers=user_headers)
    ).status_code == 409
    seats = list(await flow.package.db.scalars(select(BuildSeat)))
    assert len(seats) == 2
    for seat in seats:
        await flow.package.db.delete(seat)
    await flow.package.db.commit()
    assert (
        await flow.client.post(player + "/reset-mods", headers=user_headers)
    ).status_code == 204
    assert await flow.action("uninstall") == "removing"
    assert await flow.run() == "removed"
    assert (flow.package.folder / "game").exists()
    assert not storage.folder(UUID(job["attempt"]), setup=False).exists()
    assert flow.package.game.extra_data == {"custom": "preserved"}
    replacement = await flow.begin()
    assert replacement["phase"] == "waiting" and replacement["id"] != job["id"]


async def test_cancelled_receipt_stays_resolved_but_a_new_request_can_start_over(
    flow, test_user
):
    from types import SimpleNamespace

    pkg = flow.package
    db = pkg.db
    data = {
        "title": "Second attempt",
        "source": "download",
        "product": str(pkg.game.guid),
        "edition": "Standard",
        "release": "v1",
        "path": str(pkg.folder),
        "manifest": storage.inspect_package(
            pkg.folder, None, library=pkg.folder.parent
        )[1],
    }
    old = SimpleNamespace(guid=uuid4(), user_guid=test_user.guid)
    first, created = await queue.enqueue(db, pkg.game.guid, **data, download=old)
    assert created
    await db.commit()
    flow.guid = first.guid
    flow.url = f"{API}/{flow.guid}"
    await flow.detail()
    assert await flow.action("cancel") == "discarding"
    assert await flow.run() == "cancelled"
    repeated, created = await queue.enqueue(db, pkg.game.guid, **data, download=old)
    assert not created and repeated.phase == "cancelled" and repeated.guid == first.guid
    assert repeated.fingerprint is None

    new = SimpleNamespace(guid=uuid4(), user_guid=test_user.guid)
    second, created = await queue.enqueue(db, pkg.game.guid, **data, download=new)
    assert created and second.phase == "waiting" and second.guid != first.guid
    fresh_id = second.guid
    await db.commit()
    assert await flow.action("retry", 409) == "conflicting_build"
    assert (await flow.detail())["phase"] == "cancelled"
    assert (await db.get(GameBuild, fresh_id)).phase == "waiting"


async def test_setup_protects_source_and_published_build_during_replacement(flow):
    first = await flow.begin()
    assert await flow.action("stage", plan=PLAN) == "staging"
    assert await flow.run() == "draft"
    await flow.check()
    await flow.action("publish", sharing={})
    old = flow.url
    root = flow.package.folder
    for name in [
        "Setup.exe",
        "part1.bin",
        "voice-selective-de.bin",
        "extras-optional.bin",
    ]:
        (root / name).write_bytes(b"MZinstaller")
    second = await flow.begin("2")
    assert await flow.action("stage", 409, plan=SETUP) == "missing_volume"
    (root / "part2.bin").write_bytes(b"fixture")
    await flow.action("refresh")
    await flow.action("stage", plan=SETUP)
    assert await flow.run() == "prepared"
    assert await flow.action("start") == "manual"
    call = flow.package.start.call_args.kwargs
    assert call["app_env"]["GAME_EXE"] == "/streamarr/package/Setup.exe"
    assert call["build"]["phase"] == "setup" and "grant" not in call["build"]
    assert await flow.action("finish", 409) == "verification_pending"
    attempt = UUID(second["attempt"])
    jobdir = storage.folder(attempt, setup=True)
    assert not (jobdir / "input" / "extras-optional.bin").exists()
    (jobdir / "files" / "run.exe").write_bytes(b"MZtest")
    (jobdir / "reports" / "status.json").write_text(
        json.dumps(
            {"attempt": str(attempt), "last": "", "state": "finished", "code": 0}
        )
    )
    assert await flow.action("finish") == "checking"
    assert await flow.run() == "draft"
    assert not jobdir.exists()
    assert flow.package.game.extra_data["coordinator"]["managed_build"] == first["id"]
    await flow.check({"executable": "run.exe"})
    await flow.action("publish", sharing={})
    assert flow.package.game.extra_data["coordinator"]["managed_build"] == second["id"]
    flow.url = old
    await flow.detail()
    assert await flow.action("rollback") == "published"
    assert flow.package.game.extra_data["coordinator"]["managed_build"] == first["id"]


async def test_cancel_retry_and_space_failure_are_durable(flow, monkeypatch):
    job = await flow.begin()
    await flow.action("stage", plan=PLAN)
    monkeypatch.setattr(storage, "free_bytes", lambda: 1)
    await worker.work_once(flow.package.db, flow.guid)
    detail = await flow.detail()
    assert (detail["phase"], detail["reason"]) == ("failed", "space")
    assert await flow.action("retry") == "resetting"
    assert await flow.run() == "waiting"
    assert flow.version["attempt"] != job["attempt"]
    assert await flow.action("cancel") == "discarding"
    assert await flow.run() == "cancelled"
    assert (flow.package.folder / "asset.dat").read_text() == "asset"


async def test_worker_waits_for_the_runtime_even_when_the_session_is_missing(flow):
    import httpx

    result = await flow.begin()
    await flow.action("stage", plan=PLAN)
    assert await flow.run() == "draft"
    assert await flow.action("test", draft=DRAFT) == "testing"
    target = storage.folder(UUID(result["attempt"]), setup=False)
    flow.package.live.return_value = {**LIVE, "alive": False}
    missing = httpx.Response(
        404, request=httpx.Request("POST", "https://fixture.invalid/api/stop")
    )
    coordinator.stop_session.side_effect = httpx.HTTPStatusError(
        "Missing", request=missing.request, response=missing
    )
    assert await flow.run(now=True) == "stopping"
    assert await flow.run(now=True) == "stopping"
    assert flow.details["session"] and target.exists()
    assert await flow.action("cancel", 409) == "phase_changed"
    coordinator.stop_session.side_effect = None
    coordinator.stop_session.return_value = {"status": "absent"}
    db = flow.package.db
    job = await db.get(GameBuild, flow.guid, populate_existing=True)
    job.due_at = queue.now()
    await db.commit()
    assert await worker.work_once(db, flow.guid)
    result = await flow.detail()
    assert (
        not result["session"] and result["phase"] == "failed" and result["checks"] == 0
    )
    assert target.exists() and (target / "files" / "game").exists()
    assert await flow.action("cancel") == "discarding"
    assert await flow.run() == "cancelled"
    assert not target.exists() and (flow.package.folder / "game").exists()


async def test_absence_does_not_count_as_a_successful_test(flow):
    await flow.begin()
    await flow.action("stage", plan=PLAN)
    await flow.run()
    await flow.action("test", draft=DRAFT)
    coordinator.stop_session.return_value = {"status": "absent"}
    assert await flow.action("confirm_test", 409) == "shutdown_unknown"
    assert (await flow.detail())["checks"] == 0
    assert await flow.action("publish", 409, sharing={}) == "phase_changed"


async def test_runtime_keeps_a_version_pinned_when_an_acknowledgement_is_lost(flow):
    data = await flow.begin()
    await flow.action("stage", plan=PLAN)
    assert await flow.run() == "draft"
    base = storage.folder(UUID(data["attempt"]), setup=False)
    open_file = base / "files" / "game"
    coordinator.installation_snapshots.return_value = (
        [
            {
                "runner_id": "default",
                "build_attempt": data["attempt"],
                "session_id": "0123456789abcdef",
                "user_id": "setup-" + UUID(data["attempt"]).hex,
            }
        ],
        {"default"},
        set(),
    )
    assert await flow.action("test", 409, draft=DRAFT) == "build_busy"
    flow.package.start.assert_not_awaited()
    assert not (base / "control" / "policy.json").exists()
    assert await flow.action("cancel") == "discarding"
    assert await flow.run() == "cleanup_failed"
    assert flow.details["reason"] == "build_busy"
    assert open_file.exists() and not (base / "ready").exists()
    coordinator.installation_snapshots.return_value = ([], set(), {"default"})
    assert await flow.action("retry_cleanup") == "discarding"
    assert await flow.run() == "cleanup_failed"
    assert flow.details["reason"] == "host_unavailable" and open_file.exists()
    coordinator.installation_snapshots.return_value = ([], {"default"}, set())
    assert await flow.action("retry_cleanup") == "discarding"
    assert await flow.run() == "cancelled"
    assert not base.exists()


async def test_broker_cannot_change_runner_between_approvals(flow):
    await flow.begin()
    await flow.action("stage", plan=PLAN)
    await flow.run()
    assert await flow.action("test", draft=DRAFT) == "testing"
    assert await flow.action("confirm_test") == "tested"
    assert flow.details["checks"] == 1
    flow.package.start.side_effect = lambda **kw: {
        "session_id": uuid4().hex[:16],
        "runner_pin": "sha256:" + "e" * 64,
    }
    assert await flow.action("test", 409) == "runner_changed"
    assert (await flow.detail())["checks"] == 1
    assert flow.details["plan"]["runner_pin"] == PIN
    assert await flow.action("publish", 409, sharing={}) == "phase_changed"


async def test_suggest_runner_and_profile_uses_only_registered_names_and_never_starts(
    flow, monkeypatch
):
    from streamarr.modules.automation.schemas.assistant import AssistantConfig
    from streamarr.modules.automation.services import assistant

    await flow.begin()

    async def suggest():
        return await flow.client.post(
            flow.url + "/suggest", headers=flow.headers, json=flow.version
        )

    assert (await suggest()).status_code == 409
    client = assistant.Connection(
        AssistantConfig(
            endpoint="https://unused.invalid",
            installation={
                "enabled": True,
                "model": "assistant",
            },
        )
    )
    monkeypatch.setattr(assistant, "connection", lambda _: client)
    answer = AsyncMock(
        return_value={"program": 0, "runner": "linux", "role": "portable"}
    )
    monkeypatch.setattr(assistant.Connection, "propose", answer)
    suggestion = await suggest()
    assert suggestion.status_code == 200, suggestion.text
    assert suggestion.json() == {
        "runner": "linux",
        "role": "portable",
        "program": {"executable": "game", "working": "", "arguments": []},
    }
    assert answer.await_args.args[1] == {
        "stage": "package",
        "candidates": [{"program": 0, "runner": "linux", "name": "game"}],
    }
    assert not answer.await_args.kwargs
    await flow.action("stage", plan=PLAN)
    await flow.run()
    answer.return_value = {"program": 0, "runner": "linux", "role": "game"}
    assert (await suggest()).json()["program"]["executable"] == "game"
    assert answer.await_args.args[1]["stage"] == "profile"
    assert (await flow.detail())["phase"] == "draft"
    answer.return_value = {
        "program": 0,
        "runner": "linux",
        "role": "game",
        "command": "do something",
    }
    assert (await suggest()).json()["detail"] == "unsafe_response"
    flow.package.start.assert_not_awaited()


async def test_unavailable_or_mismatched_program_is_never_proposed(flow, monkeypatch):
    from streamarr.modules.automation.schemas.assistant import AssistantConfig
    from streamarr.modules.automation.services import assistant

    await flow.begin()
    client = assistant.Connection(
        AssistantConfig(
            endpoint="https://unused.invalid",
            installation={"enabled": True, "model": "test"},
        )
    )
    monkeypatch.setattr(assistant, "connection", lambda _: client)
    answer = AsyncMock()
    monkeypatch.setattr(assistant.Connection, "propose", answer)
    for result in [
        {"program": 0, "runner": "wine", "role": "installer"},
        {"program": 1, "runner": "linux", "role": "portable"},
        {"program": 0, "runner": "linux", "role": "game"},
        {"program": False, "runner": "linux", "role": "portable"},
    ]:
        answer.return_value = result
        response = await flow.client.post(
            flow.url + "/suggest", headers=flow.headers, json=flow.version
        )
        assert (
            response.status_code == 409
            and response.json()["detail"] == "unsafe_response"
        )
    flow.package.start.assert_not_awaited()


async def test_store_rights_are_per_player_product_and_edition(
    flow, test_user, user_headers, tmp_path, monkeypatch
):
    from streamarr.integrations.launchers import agent
    from streamarr.integrations.launchers.inventory import Installation
    from streamarr.modules.gaming.models.installations import StoreLibrary
    from streamarr.modules.settings.services.store import SettingsService

    db, client = flow.package.db, flow.client
    monkeypatch.setenv("COORDINATOR_STATE_DIR", str(tmp_path))
    await SettingsService(db).set("permissions.game_launchers_enabled", True)
    await db.commit()
    assert (
        await client.put(
            "/api/libraries/games/config",
            headers=flow.headers,
            json={"allowed_launchers": ["gog", "epic"]},
        )
    ).status_code == 200
    assert (
        await client.put(
            f"/api/users/{test_user.guid}/permission-overrides",
            headers=flow.headers,
            json={"game_launchers_enabled": True},
        )
    ).status_code == 200
    payload = {
        "game": str(flow.package.game.guid),
        "source": "gog",
        "product": "store-title",
        "release": "1",
        "directory": "starter",
    }
    assert (
        await client.post(API, json=payload, headers=flow.headers)
    ).status_code == 422
    job = await flow.begin(source="gog", product="1234")
    await flow.action("stage", plan={**PLAN, "edition": "Gold"})
    assert await flow.run() == "draft"
    await flow.check()
    assert await flow.action("publish", 409, sharing={"seats": 1}) == "verify_store"
    rights = {"seats": 1, "players": [str(test_user.guid)]}
    assert await flow.action("publish", sharing=rights) == "published"

    path = "/api/coordinator/store-libraries/"
    url = f"/api/coordinator/launch/{job['game']}"
    monkeypatch.setenv("STREAMARR_LAUNCHER_REVOKE", "")

    async def synchronize(store, product, *, conflict=False):
        assert (
            await client.post(path + store + "/refresh", json={}, headers=user_headers)
        ).status_code == 200
        link = await db.get(
            StoreLibrary, (test_user.guid, store), populate_existing=True
        )
        outbox = (
            tmp_path
            / "apps_state"
            / ".launcher_inventory"
            / str(test_user.guid)
            / str(link.binding)
        )
        outbox.mkdir(parents=True, exist_ok=True)
        monkeypatch.setattr(agent, "OUTBOX", outbox)
        monkeypatch.setenv("STREAMARR_LAUNCHER_BINDING", str(link.binding))
        monkeypatch.setenv("STREAMARR_LAUNCHER_SYNC", str(link.sync_id))
        games = [Installation(store, product, "Starter")]
        if conflict:
            games += [Installation(store, product, "Other edition"), games[0]]
        agent.report_library(store, games)
        assert (
            await client.post(path + store + "/collect", headers=user_headers)
        ).json() == {"status": "partial" if conflict else "ready"}

    assert (await client.post(url, headers=user_headers, json={})).status_code == 403
    await synchronize("epic", "1234")
    await synchronize("gog", "1235")
    assert (await client.post(url, headers=user_headers, json={})).status_code == 403
    await synchronize("gog", "1234", conflict=True)
    view = (await client.get(path.rstrip("/"), headers=user_headers)).json()
    assert (
        next(g for g in view[1]["games"] if g["ref"] == "1234")["access"] == "unknown"
    )
    assert (await client.post(url, headers=user_headers, json={})).status_code == 403
    await synchronize("gog", "1234")
    epic, gog = (await client.get(path.rstrip("/"), headers=user_headers)).json()
    assert epic["games"][0]["ref"] == gog["games"][0]["ref"] == "1234"
    assert not epic["games"][0]["builds"]
    assert gog["games"][0]["builds"][0]["edition"] == "Gold"
    assert (await client.post(url, headers=flow.headers, json={})).status_code == 403
    assert (
        await client.post(url, headers=user_headers, json={"couch": "guest"})
    ).status_code == 403
    flow.package.start.reset_mock()
    assert (await client.post(url, headers=user_headers, json={})).status_code == 200
    flow.package.start.assert_awaited_once()
    agent.report_library("gog", [], status="signed_out")
    denied = await client.post(url, headers=user_headers, json={})
    assert denied.status_code == 403 and denied.json()["detail"] == "verify_store"
    flow.package.start.assert_awaited_once()


async def test_verification_requires_a_compatible_runner_and_the_real_game_process(
    flow,
):
    import httpx

    await flow.begin()
    await flow.action("stage", plan=PLAN)
    await flow.run()
    start = flow.package.start
    original = start.side_effect
    start.side_effect = httpx.HTTPStatusError(
        "runner_outdated",
        request=httpx.Request("POST", "https://example.invalid/api/launch"),
        response=httpx.Response(412),
    )
    assert await flow.action("test", 409, draft=DRAFT) == "runner_outdated"
    start.side_effect = original
    assert (await flow.detail())["checks"] == 0
    assert await flow.action("test", draft=DRAFT) == "testing"
    for state in [False, None]:
        flow.package.live.return_value = {**LIVE, "program_ready": state, "age": 60}
        assert await flow.action("confirm_test", 409) == "test_incomplete"
        assert (await flow.detail())["checks"] == 0
    flow.package.live.return_value = LIVE
    assert await flow.action("confirm_test") == "tested"


async def test_split_screen_one_shared_version_four_seats_and_no_host_home_for_guests(
    flow, test_superuser, monkeypatch
):
    from streamarr.modules.gaming.services import game_saves

    build = await flow.begin()
    await flow.action("stage", plan=PLAN)
    await flow.run()
    await flow.check()
    await flow.action("publish", sharing={"seats": 4})
    host = str(test_superuser.guid)
    media = build["game"]
    launch = f"/api/coordinator/launch/{media}"
    flow.package.start.reset_mock()
    for role in ("host", "guest", "guest", "guest"):
        reply = await flow.client.post(
            launch, headers=flow.headers, json={"couch": role}
        )
        assert reply.status_code == 200, reply.text
    calls = [c.kwargs for c in flow.package.start.await_args_list]
    assert len({c["app_id"] for c in calls}) == 4
    assert calls[0]["app_id"] == f"{host}-{media}"
    assert all(c["app_id"].startswith("guest:") for c in calls[1:])
    for c in calls:
        assert c["build"] == calls[0]["build"]
        assert c["controllers"] == 1 and c["couch"] and c["fresh"]
        assert c["target_host"] == "default"
        assert not c["app_mounts"]
        assert "STREAMARR_LAUNCHER" not in c["app_env"]
    assert (
        await flow.client.post(launch, headers=flow.headers, json={"couch": "guest"})
    ).json()["detail"] == "no_build_seat"
    assert await flow.action("uninstall", 409) == "build_busy"

    request = AsyncMock(return_value={"versions": []})
    monkeypatch.setattr(game_saves, "request", request)
    result = await flow.client.post(
        f"/api/coordinator/saves/{media}",
        headers=flow.headers,
        json={"action": "status"},
    )
    assert result.status_code == 200
    args = request.await_args.args
    assert args[1:4] == (host, media, calls[0]["app_id"])
    assert args[4]["folders"] == ["streamarr-saves"]
    assert request.await_args.kwargs["host"] == "default"


async def test_party_controller_and_reconnect_recheck_the_specific_build(
    flow, test_superuser, test_user, user_headers, monkeypatch
):
    from streamarr.modules.gaming.routes import coordinator as routes
    from streamarr.modules.watchparty.services import games

    client = flow.client
    build = await flow.begin()
    await flow.action("stage", plan=PLAN)
    await flow.run()
    await flow.check()
    await flow.action("publish", sharing={})
    host = str(test_superuser.guid)
    game = build["game"]
    room = (await client.post("/api/parties", headers=flow.headers, json={})).json()[
        "guid"
    ]
    command = AsyncMock(
        return_value={"controllers": 1, "controller": 0, "ticket_id": str(uuid4())}
    )
    monkeypatch.setattr(games, "command", command)
    opened = await client.post(
        f"/api/coordinator/launch/{game}", headers=flow.headers, json={"party_id": room}
    )
    assert opened.status_code == 200 and opened.json()["party_shared"], opened.text
    sid = opened.json()["session_id"]
    monkeypatch.setattr(
        routes,
        "get_session_record",
        AsyncMock(
            return_value={
                "user_id": host,
                "media_id": game,
                "runner_id": "other",
                "platform": "pc",
            }
        ),
    )
    assert (
        await client.post(
            "/api/parties/join", headers=user_headers, json={"party_id": room}
        )
    ).status_code == 200

    async def reconnect(headers):
        return await client.post(
            "/api/coordinator/reconnect", headers=headers, json={"session_id": sid}
        )

    async def controller(headers, action="claim", **values):
        return await client.post(
            f"/api/parties/{room}/controller",
            headers=headers,
            json={"game_session_id": sid, "action": action, **values},
        )

    assert (await reconnect(user_headers)).status_code == 200
    assert (await controller(user_headers)).status_code == 204
    assert await flow.action("sharing", sharing={"players": [host]}) == "published"
    command.reset_mock()
    denied = await reconnect(user_headers)
    assert denied.status_code == 403 and denied.json()["detail"] == "edition_restricted"
    assert (await controller(user_headers)).status_code == 403
    assert (
        await controller(flow.headers, "pass", target=str(test_user.guid))
    ).status_code == 403
    command.assert_not_awaited()
    assert (await reconnect(flow.headers)).status_code == 200
    await flow.action("sharing", sharing={"requires_separate_installation": True})
    assert (await reconnect(flow.headers)).status_code == 403


async def test_parked_version_survives_switch_and_rollback_until_final_exit(
    flow, user_headers, test_user, monkeypatch
):
    from streamarr.modules.gaming.services import session_control

    async def publish(version):
        build = await flow.begin(version)
        await flow.action("stage", plan=PLAN)
        await flow.run()
        await flow.check()
        await flow.action("publish", sharing={"seats": 2})
        return build

    first = await publish("1")
    original_url = flow.url
    path = f"/api/coordinator/launch/{first['game']}"
    response = await flow.client.post(path, headers=user_headers, json={})
    sid = response.json()["session_id"]
    monkeypatch.setattr(
        session_control,
        "get_session_record",
        AsyncMock(return_value={"user_id": str(test_user.guid)}),
    )
    stop = AsyncMock(return_value={"status": "detached"})
    monkeypatch.setattr(session_control, "stop_session", stop)
    monkeypatch.setattr(
        session_control, "release_session", AsyncMock(return_value=None)
    )
    db = flow.package.db
    await session_control.stop_game(sid, db, test_user, end=False)
    assert await db.scalar(select(BuildSeat.guid).filter_by(session_id=sid))
    (flow.package.folder / "game").write_bytes(b"\x7fELFsecond")
    second = await publish("2")
    current_url = flow.url
    another = await flow.client.post(path, headers=flow.headers, json={})
    assert another.status_code == 200
    assert flow.package.start.await_args.kwargs["build"]["attempt"] == second["attempt"]
    assert (
        await flow.client.post(path, headers=flow.headers, json={"couch": "guest"})
    ).status_code == 409
    flow.url = original_url
    assert (await flow.detail())["phase"] == "superseded"
    assert await flow.action("uninstall", 409) == "build_busy"
    assert await flow.action("rollback") == "published"
    flow.url = current_url
    assert (await flow.detail())["phase"] == "superseded"
    assert await flow.action("uninstall", 409) == "build_busy"
    stop.return_value = {"status": "stopped"}
    await session_control.stop_game(sid, db, test_user, end=True)
    await db.rollback()
    assert not await db.scalar(select(BuildSeat.guid).filter_by(session_id=sid))
    assert await db.scalar(
        select(BuildSeat.guid).filter_by(session_id=another.json()["session_id"])
    )
    assert all(
        (storage.folder(UUID(job["attempt"]), setup=False) / "files" / "game").exists()
        for job in [first, second]
    )


async def test_protect_pending_attachments_and_recover_missing_docker_seats(
    flow, test_user
):
    from datetime import timedelta

    from streamarr.modules.gaming.services.installs import access

    job = await flow.begin()
    await flow.action("stage", plan=PLAN)
    await flow.run()
    await flow.check()
    await flow.action("publish", sharing={"seats": 2})
    db = flow.package.db
    seat = BuildSeat(owner=test_user.guid, build=flow.guid)
    db.add(seat)
    await db.commit()
    row = {
        "runner_id": "default",
        "session_id": "a" * 16,
        "build_attempt": job["attempt"],
        "user_id": str(test_user.guid),
    }
    snapshot = coordinator.installation_snapshots
    snapshot.return_value = ([row], {"default"}, set())
    await access.reconcile(db)
    assert (await db.scalars(select(BuildSeat))).one().session_id is None
    await access.attach(db, seat, row["session_id"])
    await access.reconcile(db)
    assert (await db.scalars(select(BuildSeat))).one().guid == seat.guid

    await db.delete(seat)
    await db.commit()
    # If the API vanished after the container started, its slot is recovered.
    await access.reconcile(db)
    recovered = (await db.scalars(select(BuildSeat))).one()
    assert recovered.session_id == row["session_id"]
    recovered.created_at = queue.now() - timedelta(minutes=30)
    await db.commit()
    snapshot.return_value = ([], set(), {"default"})
    await access.reconcile(db)
    assert await db.scalar(select(BuildSeat.guid)) == recovered.guid
    snapshot.return_value = ([], {"default"}, set())
    await access.reconcile(db)
    assert not await db.scalar(select(BuildSeat.guid))


async def test_uncertain_launch_pins_last_seat_until_coordinator_proves_idle(flow):
    from datetime import timedelta

    from streamarr.modules.gaming.services.installs import access

    job = await flow.begin()
    await flow.action("stage", plan=PLAN)
    await flow.run()
    await flow.check()
    await flow.action("publish", sharing={"seats": 1})
    path = f"/api/coordinator/launch/{job['game']}"
    db = flow.package.db

    # A rejected request has no running game and frees the slot immediately.
    flow.package.start.side_effect = coordinator.ProfileInUse()
    assert (
        await flow.client.post(path, headers=flow.headers, json={})
    ).status_code == 423
    assert (await db.scalars(select(BuildSeat))).first() is None

    # The game could be running even when the response was lost in transit.
    flow.package.start.side_effect = TimeoutError()
    assert (
        await flow.client.post(path, headers=flow.headers, json={})
    ).status_code == 502
    pending = (await db.scalars(select(BuildSeat))).one()
    assert not pending.session_id
    await access.reconcile(db)
    again = await flow.client.post(path, headers=flow.headers, json={})
    assert again.json()["detail"] == "no_build_seat"
    assert await flow.action("uninstall", 409) == "build_busy"
    pending.created_at = queue.now() - timedelta(minutes=10)
    await db.commit()
    coordinator.installation_snapshots.return_value = ([], set(), {"default"})
    await access.reconcile(db)
    assert (await db.scalars(select(BuildSeat))).one() == pending
    coordinator.installation_snapshots.return_value = ([], {"default"}, set())
    await access.reconcile(db)
    assert not await db.scalar(select(BuildSeat.guid))


async def test_conflicting_private_paths_are_rejected_before_launch(flow):
    data = flow.package.folder / "Data"
    data.mkdir()
    (data / "Config.ini").write_bytes(b"fixture")
    await flow.begin()
    await flow.action("stage", plan=PLAN)
    assert await flow.run() == "draft"
    for custom in [
        {"saves": ["data/Saves"]},
        {"mods": ["asset.dat/Mods"]},
        {"mods": ["Data/Config.ini"]},
        {"mods": ["New/Mods"], "saves": ["new/Saves"]},
        {"writable": ["Data/Config.ini"], "saves": ["data/Saves"]},
    ]:
        assert (
            await flow.action("test", 409, draft={**DRAFT, **custom})
            == "private_path_conflict"
        )
    flow.package.start.assert_not_awaited()
    assert (await flow.detail())["phase"] == "draft"
    fixed = {
        **DRAFT,
        "saves": ["Data/Saves"],
        "mods": ["Data/Mods"],
        "writable": ["Data/Config.ini"],
    }
    assert await flow.action("test", draft=fixed) == "testing"


async def test_editable_data_is_restricted_to_verified_content_and_runner_capabilities(
    flow, user_headers
):
    folder = flow.package.folder
    (folder / "Options").mkdir()
    (folder / "Options/template.xml").write_bytes(b"sample")
    (folder / "Games").mkdir()
    (folder / "Games/plugin.dll").write_bytes(b"MZ")
    job = await flow.begin()
    await flow.action("stage", plan=PLAN)
    assert await flow.run() == "draft"
    for paths in (
        ["game"],
        ["asset.dat", "ASSET.DAT"],
        ["Options", "Options/a"],
        ["../other"],
        ["save/sub"],
        ["Mods"],
    ):
        await flow.action("test", 422, draft={**DRAFT, "writable": paths})
    for paths in (
        ["other"],
        ["assets"],
        ["Options/missing"],
        ["Games"],
        ["Games/plugin.dll"],
    ):
        assert (
            await flow.action("test", 409, draft={**DRAFT, "writable": paths})
            == "invalid_writable"
        )
    await flow.action(
        "test",
        422,
        draft={"executable": "game", "writable": ["asset.dat"], "workspace": False},
    )
    flow.package.start.assert_not_awaited()
    draft = {**DRAFT, "writable": ["asset.dat", "Options"]}
    await flow.action("test", draft=draft)
    assert flow.details["writable_bytes"] == 11
    assert flow.details["draft"]["writable"] == draft["writable"]
    assert flow.package.start.await_args.kwargs["build"]["private_data"] is True
    assert await flow.action("confirm_test") == "tested"
    assert await flow.action("test", 409, draft=DRAFT) == "profile_changed"
    assert await flow.action("test", draft=draft) == "testing"
    assert await flow.action("confirm_test") == "review"
    await flow.action("publish", sharing={"seats": 2})
    response = await flow.client.post(
        f"/api/coordinator/launch/{job['game']}", headers=user_headers, json={}
    )
    assert response.status_code == 200
    launch = flow.package.start.await_args.kwargs
    assert launch["build"]["private_data"] is True
    assert "writable" not in response.json()
