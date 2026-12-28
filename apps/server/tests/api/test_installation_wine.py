"""A shared installation retains the Wine version reviewed by its administrator."""

import pytest
from pydantic import ValidationError

from streamarr.integrations.launchers import wine
from streamarr.modules.gaming.services import container_profiles, runner_packages
from streamarr.modules.gaming.services.installs import engines, storage
from streamarr.modules.gaming.services.installs.contracts import Plan
from tests.gaming.fixtures.build_api import API, DRAFT, PLAN, SETUP
from tests.gaming.fixtures.build_api import installation_flow as installation_flow

PIN = "11.16-staging"
WINDOWS = {**PLAN, "runner": "wine"}
GAME = {**DRAFT, "executable": "Play.exe"}


@pytest.mark.parametrize(
    "plan",
    [
        {**PLAN, "wine_version": PIN},
        {**WINDOWS, "wine_version": "latest"},
        {**WINDOWS, "wine_version": PIN, "proton_version": "11-20"},
    ],
)
def test_only_wine_can_pin_a_supported_wine_release(plan):
    with pytest.raises(ValidationError):
        Plan.model_validate(plan)


def test_a_published_build_never_silently_substitutes_a_different_package():
    plan = {**WINDOWS, "wine_version": PIN, "packages": engines.pins(None, PIN)}
    assert (
        engines.environment(plan)["STREAMARR_RUNTIME_PACKAGE"]
        == wine.BUILDS[PIN].sha256
    )
    for patch in (
        {"packages": {}},
        {"runner": "linux"},
        {"wine_version": wine.BUNDLED},
        {"wine_version": "11.23"},
    ):
        with pytest.raises(storage.InstallError, match="runner_changed"):
            engines.environment({**plan, **patch})
    assert not engines.environment(WINDOWS)


@pytest.mark.parametrize("override", [None, "11.23", wine.BUNDLED])
async def test_defaults_are_frozen_before_both_tests_and_published_play(
    flow, user_headers, monkeypatch, override
):
    monkeypatch.setattr(runner_packages, "acquire", runner_packages.package_key)
    profile = await container_profiles.platform_runner(flow.package.db, "wine")
    profile.env = {"STREAMARR_WINE_VERSION": PIN}
    await flow.package.db.commit()
    (flow.package.folder / "Play.exe").write_bytes(b"MZfixture")
    job = await flow.begin()
    choices = (await flow.client.get(API + "/options", headers=flow.headers)).json()
    engine = next(row for row in choices["runners"] if row["id"] == "wine")
    assert engine["default_version"] == PIN
    assert engine["versions"] == list(wine.VERSIONS)
    plan = {**WINDOWS, "wine_version": override}
    assert await flow.action("stage", plan=plan) == "staging"
    expected = override or PIN
    profile.env = {"STREAMARR_WINE_VERSION": "11.23" if expected == PIN else PIN}
    await flow.package.db.commit()
    assert await flow.run() == "draft"
    assert flow.details["plan"]["wine_version"] == expected
    await flow.check(GAME)
    env = flow.package.start.await_args.kwargs["app_env"]
    if expected == wine.BUNDLED:
        assert "STREAMARR_WINE_VERSION" not in env
        assert "STREAMARR_RUNTIME_PACKAGE" not in env
    else:
        assert env["STREAMARR_WINE_VERSION"] == expected
        assert env["STREAMARR_RUNTIME_PACKAGE"] == wine.BUILDS[expected].sha256
    assert await flow.action("publish", sharing={}) == "published"
    response = await flow.client.post(
        f"/api/coordinator/launch/{job['game']}", headers=user_headers, json={}
    )
    assert response.status_code == 200, response.text[:280]
    assert flow.package.start.await_args.kwargs["app_env"] == env


async def test_setup_receives_the_reviewed_wine_package(flow, monkeypatch):
    monkeypatch.setattr(runner_packages, "acquire", runner_packages.package_key)
    plan = {**SETUP, "runner": "wine", "wine_version": PIN}
    for name in ["Setup.exe", *plan["components"], *plan["required"]]:
        (flow.package.folder / name).write_bytes(b"MZfixture")
    await flow.begin()
    assert await flow.action("stage", plan=plan) == "staging"
    assert await flow.run() == "prepared"
    assert await flow.action("start") == "manual"
    setup = flow.package.start.await_args.kwargs
    assert setup["app_env"]["STREAMARR_WINE_VERSION"] == PIN
    assert setup["app_env"]["STREAMARR_RUNTIME_PACKAGE"] == wine.BUILDS[PIN].sha256
