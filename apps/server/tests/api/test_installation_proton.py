"""Managed GE-Proton must stay bound to the reviewed tool, host and private profile."""

import json
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from streamarr.integrations.launchers import proton
from streamarr.integrations.launchers.install import SetupError
from streamarr.modules.computing.services import runners
from streamarr.modules.gaming.models.installations import GameBuild
from streamarr.modules.gaming.services import coordinator, runner_packages
from streamarr.modules.gaming.services.installs import agent, engines, storage, worker
from streamarr.modules.gaming.services.installs.contracts import Plan
from tests.gaming.fixtures.build_api import API, DRAFT, PLAN, SETUP
from tests.gaming.fixtures.build_api import installation_flow as installation_flow

WINDOWS = {**PLAN, "runner": "proton", "proton_version": proton.DEFAULT.version}
GAME = {**DRAFT, "executable": "Play.exe"}


@pytest.mark.parametrize(
    "plan",
    [
        {**PLAN, "proton_version": proton.DEFAULT.version},
        {**WINDOWS, "proton_version": None},
        {**WINDOWS, "proton_version": "latest"},
    ],
)
def test_require_an_explicit_supported_version(plan):
    with pytest.raises(ValidationError):
        Plan.model_validate(plan)


def allow_proton(monkeypatch):
    node = runners.Host(
        policy=runners.Stored(id="default", proton_apparmor=True),
        url="https://unused.invalid",
        secret="fixture" * 10,
    )
    monkeypatch.setattr(runners, "by_id", AsyncMock(return_value=node))
    monkeypatch.setattr(runners, "hosts", AsyncMock(return_value=[node]))
    monkeypatch.setattr(runner_packages, "acquire", runner_packages.package_key)
    return node


@pytest.mark.parametrize("version", list(proton.BUILDS))
async def test_proton_portable_rechecks_the_host_tools_and_profile(
    flow, user_headers, monkeypatch, version
):
    (flow.package.folder / "Play.exe").write_bytes(b"MZfixture")
    job = await flow.begin()
    options = API + "/options"

    async def choices():
        return (await flow.client.get(options, headers=flow.headers)).json()["runners"]

    assert "proton" not in {r["id"] for r in await choices()}
    plan = {**WINDOWS, "proton_version": version}
    assert await flow.action("stage", 409, plan=plan) == "proton_disabled"
    node = allow_proton(monkeypatch)
    engine = next(r for r in await choices() if r["id"] == "proton")
    assert version in engine["versions"] and engine["hosts"] == ["default"]
    assert await flow.action("stage", plan=plan) == "staging"
    assert await flow.run() == "draft"
    pins = engines.pins(version)
    assert len(pins) == 2 and pins == flow.details["plan"]["packages"]
    assert pins != engines.pins(next(v for v in proton.BUILDS if v != version))
    node.policy.proton_apparmor = False
    assert await flow.action("test", 409, draft=GAME) == "proton_disabled"
    node.policy.proton_apparmor = True
    await flow.check(GAME)
    test = flow.package.start.await_args.kwargs
    env = test["app_env"]
    assert env["STREAMARR_PROTON_VERSION"] == version
    assert env["STREAMARR_GE_PROTON"] == "1"
    assert all(env[k] == v for k, v in pins.items())
    assert test["docker_image"] == engine["image"] and test["build"]["phase"] == "test"
    assert coordinator._launch_options(
        node.policy, test["app_id"], env, build=test["build"]
    )["valve_apparmor"]
    assert "valve_apparmor" not in coordinator._launch_options(
        node.policy, test["app_id"], env
    )
    node.policy.proton_apparmor = False
    assert await flow.action("publish", 409, sharing={}) == "proton_disabled"
    node.policy.proton_apparmor = True
    assert await flow.action("publish", sharing={}) == "published"
    url = f"/api/coordinator/launch/{job['game']}"
    response = await flow.client.post(url, headers=user_headers, json={})
    assert response.status_code == 200, response.text[:280]
    play = flow.package.start.await_args.kwargs
    assert play["app_env"] == env and play["build"]["phase"] == "play"
    assert not play["app_id"].startswith("guest:")
    node.policy.proton_apparmor = False
    assert (
        await flow.client.post(url, headers=user_headers, json={})
    ).status_code == 409


async def test_proton_package_failure_stops_before_staging(flow, monkeypatch):
    allow_proton(monkeypatch)
    (flow.package.folder / "Play.exe").write_bytes(b"MZfixture")
    await flow.begin()
    assert await flow.action("stage", plan=WINDOWS) == "staging"
    monkeypatch.setattr(
        runner_packages,
        "stage_packages",
        AsyncMock(side_effect=SetupError("test error")),
    )
    assert await worker.work_once(flow.package.db, flow.guid)
    detail = await flow.detail()
    assert detail["phase"] == "failed" and detail["reason"] == "package_unavailable"
    flow.package.start.assert_not_awaited()


def test_version_and_package_must_agree():
    plan = {**WINDOWS, "packages": engines.pins(proton.DEFAULT.version)}
    assert engines.environment(plan)["STREAMARR_GE_PROTON"] == "1"
    for patch in (
        {"packages": {}},
        {"runner": "wine"},
        {"proton_version": proton.SNIPER.version},
    ):
        with pytest.raises(storage.InstallError, match="runner_changed"):
            engines.environment({**plan, **patch})


@pytest.mark.parametrize("runner,drive", [("proton", "I:\\"), ("wine", "S:\\")])
async def test_manual_installer_checks_result_even_when_output_exists(
    flow, monkeypatch, runner, drive
):
    node = allow_proton(monkeypatch)
    plan = {**SETUP, "runner": runner}
    if runner == "proton":
        plan["proton_version"] = proton.SNIPER.version
    for name in ["Setup.exe", *plan["components"], *plan["required"]]:
        (flow.package.folder / name).write_bytes(b"MZsetup")
    await flow.begin()
    assert await flow.action("stage", plan=plan) == "staging"
    assert await flow.run() == "prepared"
    assert await flow.action("start") == "manual"
    job = await flow.package.db.get(GameBuild, flow.guid)
    assert (
        flow.details["destination"]
        == agent._context(job, 1280, 720)["destination"]
        == drive
    )
    assert agent._context(job, 1280, 720)["dependencies"] == []
    assert '"action":"dependency"' not in agent.contract(agent._context(job, 1280, 720))
    call = flow.package.start.await_args.kwargs
    assert call["build"]["phase"] == "setup"
    if runner == "proton":
        assert coordinator._launch_options(
            node.policy, call["app_id"], call["app_env"], build=call["build"]
        )["valve_apparmor"]
    root = storage.folder(job.attempt, setup=True)
    (root / "files" / "Play.exe").write_bytes(b"MZnotready")
    (root / "reports" / "status.json").write_text(
        json.dumps(
            {"attempt": str(job.attempt), "last": "", "state": "failed", "code": 20}
        )
    )
    assert await flow.action("finish", 409) == "verification_pending"
    with pytest.raises(storage.InstallError, match="setup_failed"):
        await worker._report(job)
    assert not flow.package.game.extra_data.get("coordinator")
