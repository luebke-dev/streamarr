"""Use only synthetic programs. No vendor downloads or existing prefixes."""

import os
from unittest.mock import Mock, patch

import pytest
from fastapi import HTTPException

from streamarr.integrations.launchers import bootstrap, wine
from streamarr.integrations.launchers.catalog import runner_image
from streamarr.integrations.launchers.install import SetupError
from streamarr.integrations.launchers.recipes import INSTALLERS
from streamarr.modules.gaming.services import container_profiles, runner_packages
from streamarr.modules.gaming.services.runner_catalog import runner_manifest

CONFIG = {"docker_image": runner_image("wine")}
VERSION = "STREAMARR_WINE_VERSION"
SLOT = "STREAMARR_RUNTIME_PACKAGE"


async def test_default_and_explicit_reset_do_not_download_or_replace_existing_settings(
    monkeypatch,
):
    fetch = Mock()
    monkeypatch.setattr(runner_packages, "acquire", fetch)
    assert await runner_packages.prepare(CONFIG, None) is None
    env = {"GAME_EXE": "/games/Play.exe", "WINEARCH": "wow64"}
    for settings in (env, env | {VERSION: wine.BUNDLED}):
        assert await runner_packages.prepare(CONFIG, settings) == env
    fetch.assert_not_called()
    assert "wine_versions" not in runner_manifest("linux")
    assert runner_manifest("wine")["default_wine"] == wine.BUNDLED


@pytest.mark.parametrize("version", wine.BUILDS)
async def test_one_version_per_game_or_launcher_uses_the_same_runtime_slot(
    monkeypatch, version
):
    assert version in runner_manifest("wine")["wine_versions"]
    spec = wine.BUILDS[version]
    monkeypatch.setattr(runner_packages, "acquire", runner_packages.package_key)
    settings = {VERSION: version, "GAME_EXE": "/games/Play.exe"}
    game = await runner_packages.prepare(CONFIG, settings)
    assert game == settings | {SLOT: spec.sha256}
    assert SLOT not in settings
    launcher = await runner_packages.prepare(
        CONFIG | {"state_scope": "user"},
        {VERSION: version, "STREAMARR_LAUNCHER": "battlenet"},
    )
    assert launcher[SLOT] == game[SLOT]
    assert launcher["STREAMARR_RUNNER_PACKAGE"] == INSTALLERS["battlenet"].sha256
    assert "STREAMARR_PROTON_PACKAGE" not in launcher


async def test_wrong_version_runner_or_digest_is_rejected_before_fetching(monkeypatch):
    fetch = Mock()
    monkeypatch.setattr(runner_packages, "acquire", fetch)
    settings = {VERSION: "11.16-staging"}
    for config, env in (
        (CONFIG, {VERSION: "../wine"}),
        (CONFIG, {VERSION: "latest"}),
        (CONFIG, settings | {SLOT: "a" * 64}),
        (CONFIG, settings | {"STREAMARR_GE_PROTON": "1"}),
        (CONFIG, settings | {"STREAMARR_LAUNCHER": "steam"}),
        ({"docker_image": runner_image("linux")}, settings),
        ({"docker_image": "custom:wine"}, settings),
    ):
        with pytest.raises(HTTPException) as exc:
            await runner_packages.prepare(config, env)
        assert exc.value.status_code == 422
    for value in (None, [], "https://example.invalid", "latest"):
        with pytest.raises(ValueError, match="Wine version"):
            container_profiles.validate_settings({VERSION: value})
    fetch.assert_not_called()


@pytest.mark.parametrize("version", wine.BUILDS)
def test_pinned_tools_are_active_before_wineboot_and_missing_files_never_fall_back(
    tmp_path, monkeypatch, version
):
    spec = wine.BUILDS[version]
    monkeypatch.setattr(wine, "PACKAGE_DIR", tmp_path / "runner")
    executable = tmp_path / "Play.exe"
    executable.write_bytes(b"MZfixture")
    game = tmp_path / "home"
    game.mkdir()
    env = {
        VERSION: version,
        SLOT: spec.sha256,
        "PATH": "/usr/bin",
        "WINEARCH": "win64",
        "WINESERVER": "/old/server",
        "GAME_EXE": str(executable),
    }
    with (
        patch.dict(os.environ, env, clear=True),
        patch.object(bootstrap.subprocess, "run") as run,
    ):
        for name in spec.executables:
            with pytest.raises(SetupError, match="incomplete"):
                bootstrap.prepare("wine", "", game)
            tool = tmp_path / "runtime" / name
            tool.parent.mkdir(parents=True, exist_ok=True)
            tool.write_bytes(b"fixture")
            tool.chmod(0o555)
        os.environ[SLOT] = "f" * 64
        with pytest.raises(SetupError, match="does not match"):
            bootstrap.prepare("wine", "", game)
        run.assert_not_called()
        assert "WINEPREFIX" not in os.environ
        os.environ[SLOT] = spec.sha256

        def verify_bootstrap(command, **_kwargs):
            assert command == ["/opt/streamarr/wine.sh"]
            assert os.environ["PATH"].split(os.pathsep)[0] == str(tool.parent)
            assert os.environ["WINEARCH"] == "wow64"
            assert "WINESERVER" not in os.environ
            assert os.environ["WINEPREFIX"] == str(game / ".wine")

        run.side_effect = verify_bootstrap
        assert bootstrap.prepare("wine", "", game) == ["wine", str(executable)]
        run.assert_called_once()
