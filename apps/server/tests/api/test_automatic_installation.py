"""Full installer lifecycle with local package bytes and controlled external responses."""

import json
from unittest.mock import AsyncMock
from uuid import UUID
from zipfile import ZipFile

import pytest

from streamarr.modules.automation.models.assistant import AssistantSettings
from streamarr.modules.automation.services.assistant import AssistantError, Connection
from streamarr.modules.gaming.services import coordinator
from streamarr.modules.gaming.services.game_input import KeyboardMouseInput
from streamarr.modules.gaming.services.installs import policy, queue, storage, worker
from tests.gaming.fixtures.build_api import (
    LIVE,
    PIN,
    SETUP,
)
from tests.gaming.fixtures.build_api import installation_flow as installation_flow
from tests.gaming.test_installer_assistant import frame

STEP = {
    "executable": "runtime.exe",
    "working": "",
    "purpose": "Prepare the local runtime",
    "changes": "Register the fixture for this prefix",
    "arguments": ["--offline"],
}
INSTALL = {
    **SETUP,
    "agent": True,
    "before": [STEP],
}
OUTPUT = {
    "executable": "bin/game.exe",
    "working": "bin",
    "initialize": [{**STEP, "executable": "bin/init.exe"}],
}
PROCEED = {"action": "click", "risk": "none", "purpose": "install", "x": 160, "y": 90}
AGENT = {**LIVE, "peers": 0, "viewed": False, "agent": True}


def status(flow, state, *, code=0, last=""):
    attempt = UUID(flow.version["attempt"])
    jobdir = storage.folder(attempt, setup=True)
    (jobdir / "reports" / "status.json").write_text(
        json.dumps(
            {"attempt": str(attempt), "state": state, "last": last, "code": code}
        )
    )
    return jobdir


def finish_setup(flow, different=False):
    output = status(flow, "finished") / "files" / "bin"
    output.mkdir()
    (output / "game.exe").write_bytes(b"MZupdated" if different else b"MZtest")
    (output / "init.exe").write_bytes(b"MZinit")


@pytest.fixture
async def installer(flow, monkeypatch, request):
    pkg = flow.package
    pkg.model = AsyncMock(return_value=PROCEED)
    pkg.snapshot = AsyncMock(return_value=frame("orange"))
    pkg.input = AsyncMock(return_value=True)
    monkeypatch.setattr(coordinator, "snapshot_frame", pkg.snapshot)
    monkeypatch.setattr(KeyboardMouseInput, "send", pkg.input)
    monkeypatch.setattr(Connection, "propose", pkg.model)
    # Only the temporary directory used by this test is a download root.
    monkeypatch.setattr(
        storage, "is_within_allowed_roots", lambda path: path == str(pkg.folder)
    )
    for filename in [
        "Setup.exe",
        "runtime.exe",
        "part1.bin",
        "part2.bin",
        "voice-selective-de.bin",
        "extras-optional.bin",
    ]:
        (pkg.folder / filename).write_bytes(b"MZfixture")
    pkg.db.add(
        AssistantSettings(
            id=1,
            config={
                "endpoint": "https://unused.invalid/v1",
                "installation": {
                    "enabled": True,
                    "automatic": True,
                    "model": "fixture",
                },
            },
        )
    )
    await pkg.db.commit()
    pkg.archive = getattr(request, "param", False)
    if pkg.archive:
        with ZipFile(pkg.folder / "setup.zip", "w") as archive:
            for path in sorted(pkg.folder.iterdir()):
                if path.suffix != ".zip":
                    archive.write(path, path.name)
                    path.unlink()
    await flow.begin()
    if pkg.archive:
        assert await flow.action("unpack", archive="setup.zip") == "unpacking"
        assert await flow.run() == "waiting"
    assert await flow.action("stage", plan=INSTALL) == "staging"
    assert await flow.run() == "prepared"
    assert await flow.action("start") == "installing"
    pkg.live.return_value = dict(AGENT)
    directory = status(flow, "running")
    assert not (directory / "input" / "extras-optional.bin").exists()
    scope = pkg.start.await_args.kwargs["build"]
    assert scope["grant"] and scope["phase"] == "setup"
    assert flow.details["agent"] is True
    assert scope["grant"] not in json.dumps(flow.details)
    assert not {"grant", "secret"} & set(flow.details)
    return flow


async def authorize(flow):
    assert await flow.run(now=True) == "input_review"
    approval = flow.details["proposal"]["approval"]
    pkg = flow.package
    pkg.input.assert_not_awaited()
    reply = await flow.client.get(flow.url + "/screen", headers=flow.headers)
    assert reply.status_code == 200 and reply.content == pkg.snapshot.return_value
    assert await flow.action("approve_input", approval=approval) == "installing"
    pkg.input.assert_awaited_once()
    finish_setup(flow)
    assert await flow.run(now=True) == "checking"
    assert await flow.run() == "draft"
    pkg.live.return_value = dict(LIVE)
    await flow.check(OUTPUT)
    assert await flow.action("publish", sharing={}) == "published"
    assert (
        await flow.client.put(
            flow.url + "/automatic",
            headers=flow.headers,
            json={**flow.version, "enabled": True},
        )
    ).status_code == 204
    assert (await policy.rule(pkg.db, pkg.game.guid)).policy["runner_pin"] == PIN
    pkg.previous = str(flow.guid)
    pkg.first = flow.url
    pkg.input.reset_mock()
    pkg.start.reset_mock()
    pkg.snapshot.reset_mock()
    pkg.model.reset_mock()


async def repeat(flow):
    pkg = flow.package
    job = await flow.receive(pkg.folder)
    if pkg.archive:
        assert await flow.run() == "unpacking"
        assert await flow.run() == "waiting"
    assert await flow.run() == "staging"
    return job


@pytest.mark.parametrize("installer", [True], indirect=True)
async def test_new_archive_bytes_never_inherit_execution_approval(installer):
    pkg = installer.package
    await authorize(installer)
    with ZipFile(pkg.folder / "setup.zip", "a") as archive:
        archive.writestr("not-reviewed.bin", b"unapproved")
    await repeat(installer)
    assert await worker.work_once(pkg.db, installer.guid)
    assert (await installer.detail())["reason"] == "changed_package"
    pkg.start.assert_not_awaited()
    pkg.snapshot.assert_not_awaited()


@pytest.mark.parametrize("installer", [False, True], indirect=True)
async def test_exact_verified_repeat_auto_prepares_but_never_publishes(
    installer, user_headers
):
    flow = installer
    pkg = flow.package
    await authorize(flow)
    await repeat(flow)
    assert await flow.run() == "prepared"
    assert await flow.run() == "installing"
    assert pkg.start.await_args.kwargs["build"]["runner_pin"] == PIN
    pkg.live.return_value = dict(AGENT)
    directory = status(flow, "running")
    recipe = json.loads((directory / "control" / "policy.json").read_text())
    assert (
        recipe["before"][0]["arguments"] == ["--offline"]
        and recipe["before"][0]["sha256"]
    )
    assert await flow.run(now=True) == "installing"
    pkg.input.assert_awaited_once()
    # Local progress defers new snapshots. A second delivery cannot repeat input.
    count = pkg.snapshot.await_count
    (directory / "files" / "bin").mkdir()
    (directory / "files" / "bin" / "game.exe").write_bytes(b"MZtest")
    assert await flow.run(now=True) == "installing"
    status(flow, "verifying")
    assert await flow.run(now=True) == "installing"
    assert pkg.snapshot.await_count == count and pkg.model.await_count == 1
    (directory / "files" / "bin" / "init.exe").write_bytes(b"MZinit")
    status(flow, "finished")
    assert await flow.run(now=True) == "checking"
    assert await flow.run() == "draft"
    pkg.live.return_value = {**AGENT, "agent": False}
    assert await flow.run() == "testing"
    assert await flow.run(now=True) == "tested"
    assert await flow.run() == "testing"
    assert await flow.run(now=True) == "review"
    first, second = pkg.start.await_args_list[-2:]
    assert first.kwargs["app_id"] != second.kwargs["app_id"]
    assert first.kwargs["build"]["phase"] == second.kwargs["build"]["phase"] == "test"
    assert flow.details["checks"] == 2
    assert not await worker.work_once(pkg.db, flow.guid)
    response = await flow.client.post(
        flow.url + "/actions",
        headers=user_headers,
        json={**flow.version, "action": "publish", "confirmed": True, "sharing": {}},
    )
    assert response.status_code == 403
    assert pkg.game.extra_data["coordinator"]["managed_build"] == pkg.previous
    assert await flow.action("publish", sharing={}) == "published"
    assert pkg.game.extra_data["coordinator"]["managed_build"] == str(flow.guid)


@pytest.mark.parametrize("change", ["input", "output", "disable"])
async def test_old_approval_cannot_cross_versions_or_policy_changes(installer, change):
    flow = installer
    pkg = flow.package
    await authorize(flow)
    if change == "input":
        (pkg.folder / "part2.bin").write_bytes(b"X" * 9)
    await repeat(flow)
    if change == "input":
        assert await worker.work_once(pkg.db, flow.guid)
        detail = await flow.detail()
        assert detail["phase"] == "failed" and detail["reason"] == "changed_package"
        pkg.start.assert_not_awaited()
    else:
        assert await flow.run() == "prepared"
        assert await flow.run() == "installing"
        pkg.live.return_value = dict(AGENT)
        if change == "disable":
            reply = await flow.client.put(
                flow.url + "/automatic",
                headers=flow.headers,
                json={**flow.version, "enabled": False},
            )
            assert reply.status_code == 204
            assert await flow.run(now=True) == "manual"
            assert flow.details["reason"] == "configuration_changed"
            assert not flow.details["agent"]
            assert pkg.live.await_args.kwargs["takeover"]
            pkg.snapshot.assert_not_awaited()
        else:
            finish_setup(flow, different=True)
            assert await flow.run(now=True) == "checking"
            assert await flow.run() == "draft"
            assert (
                flow.details["reason"] == "changed_package"
                and not flow.details["plan"]["automatic"]
            )
            assert not await worker.work_once(pkg.db, flow.guid)
        assert pkg.start.await_count == 1
    assert await flow.action("publish", 409, sharing={}) == "phase_changed"
    assert pkg.game.extra_data["coordinator"]["managed_build"] == pkg.previous
    pkg.input.assert_not_awaited()


async def test_agent_cannot_request_a_second_instance_of_running_setup(installer):
    pkg = installer.package
    pkg.model.return_value = {
        "action": "dependency",
        "risk": "none",
        "step": {**STEP, "executable": "Setup.exe"},
    }
    assert await installer.run(now=True) == "manual"
    assert installer.details["reason"] == "unsafe_response"
    assert installer.details["operation"] is None
    instructions, context, _frame = pkg.model.await_args.args
    assert context["dependencies"] == ["runtime.exe"]
    assert '"action":"dependency"' in instructions
    pkg.input.assert_not_awaited()
    assert not (
        storage.folder(UUID(installer.version["attempt"]), setup=True)
        / "control"
        / "next.json"
    ).exists()


async def test_one_dependency_request_needs_one_exact_admin_decision(
    installer, user_headers
):
    flow = installer
    pkg = flow.package
    pkg.model.return_value = {
        "action": "dependency",
        "risk": "none",
        "step": {**STEP, "arguments": ["--check"]},
    }
    assert await flow.run(now=True) == "step_review"
    directory = storage.folder(UUID(flow.version["attempt"]), setup=True)
    target = directory / "control" / "next.json"
    assert not target.exists()
    step = flow.details["operation"]
    assert step["operation"]["arguments"] == ["--check"]
    assert "session_id" not in step["operation"]
    assert step["operation"]["runner_pin"] == PIN
    assert step["operation"]["expires"] <= flow.details["deadline"]
    assert step["operation"]["stamp"] == flow.details["stamp"]
    denied = await flow.client.post(
        flow.url + "/actions",
        headers=user_headers,
        json={
            **flow.version,
            "action": "approve_step",
            "confirmed": True,
            "approval": step["approval"],
        },
    )
    assert denied.status_code == 403
    assert (
        await flow.action("approve_step", 409, approval="a" * 64) == "approval_changed"
    )
    assert not target.exists()
    assert await flow.action("approve_step", approval=step["approval"]) == "installing"
    command = json.loads(target.read_text())
    assert command["approval"] == step["approval"]
    assert command["operation"]["arguments"] == ["--check"]
    assert (
        await flow.action("approve_step", 409, approval=step["approval"])
        == "phase_changed"
    )
    status(flow, "dependency", last=step["approval"])
    assert await flow.run(now=True) == "installing"
    assert pkg.model.await_count == 1
    assert await flow.action("finish", 409) == "verification_pending"
    status(flow, "finished", last=step["approval"])
    assert await flow.run(now=True) == "checking"


@pytest.mark.parametrize(
    "reason",
    [
        "timeout",
        "login",
        "no_signal",
        "revoked",
        "misleading_input",
        "misleading_command",
    ],
)
async def test_pause_once_before_human_takeover(installer, reason, monkeypatch):
    flow = installer
    pkg = flow.package
    notice = AsyncMock()
    monkeypatch.setattr(queue, "notify_review", notice)
    if reason == "timeout":
        pkg.model.side_effect = AssistantError("timeout", temporary=True)
    elif reason in {"misleading_input", "misleading_command"}:
        field = "arguments" if reason == "misleading_command" else "purpose"
        hidden = "pick\u202edot"
        pkg.model.return_value = {
            "action": "dependency",
            "risk": "none",
            "step": {**STEP, field: [hidden] if field == "arguments" else hidden},
        }
    elif reason == "login":
        pkg.model.return_value = {
            "action": "click",
            "risk": "none",
            "purpose": "confirm login",
            "x": 330,
            "y": 110,
        }
    elif reason == "revoked":
        settings = await pkg.db.get(AssistantSettings, 1)
        settings.config = {}
        await pkg.db.commit()
    else:
        pkg.live.return_value = {**AGENT, "frame": False, "age": 100}
    assert await flow.run(now=True) == "manual"
    assert not flow.details["agent"]
    pkg.input.assert_not_awaited()
    if reason in {"revoked", "no_signal"}:
        pkg.snapshot.assert_not_awaited()
    notice.assert_awaited_once()
    pkg.live.return_value = dict(LIVE)
    assert await flow.run(now=True) == "manual"
    notice.assert_awaited_once()
    assert pkg.start.await_count == 1
    assert not flow.details["operation"] and not flow.details["proposal"]
    assert await flow.action("cancel") == "discarding"
    assert await flow.run() == "cancelled"
    assert (pkg.folder / "Setup.exe").is_file()
