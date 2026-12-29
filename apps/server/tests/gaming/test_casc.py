"""Exercise Battle.net's storage contract without a network or user files."""

from pathlib import Path
from unittest.mock import patch

import pytest

from streamarr.integrations.launchers import bootstrap, casc
from streamarr.integrations.launchers.install import SetupError


@pytest.fixture
def home(tmp_path, monkeypatch):
    folder = tmp_path / "home"
    folder.mkdir()
    monkeypatch.delenv("WINEPREFIX", raising=False)
    monkeypatch.setenv("GAME_EXE", str(folder / "Battle.net.exe"))
    monkeypatch.setattr(casc, "GAME", tmp_path / "game")
    monkeypatch.setattr(casc, "LIVE", tmp_path / "missing")
    monkeypatch.setattr(casc, "RESERVE", 0)
    return folder


def _install(home: Path, name: str, data: Path):
    root = home / "Games" / name
    root.mkdir(parents=True)
    (root / ".build.info").write_text("Active!DEC:1\n1")
    (root / "Data").symlink_to(data, target_is_directory=True)
    return root


def test_forever_and_classic_share_a_single_lock_through_wine_exit(home, monkeypatch):
    data = home / "shared"
    data.mkdir()
    folder = _install(home, "A", data)
    _install(home, "B", data)
    checked = []

    def run(command, **_kwargs):
        with (
            pytest.raises(SetupError, match="parked games"),
            casc.lease(data, writing=True),
        ):
            pass
        checked.append(command)
        return type("Exit", (), {"returncode": 0})()

    monkeypatch.delenv("STREAMARR_LAUNCHER", raising=False)
    with (
        patch.object(bootstrap, "prepare", return_value=["wine", "Battle.net.exe"]),
        patch.object(bootstrap.managed, "working_directory", return_value=folder),
        patch.object(bootstrap.subprocess, "run", side_effect=run),
    ):
        assert bootstrap.session("wine", home) == 0
    assert checked == [["wine", "Battle.net.exe"], ["wineserver", "-w"]]
    # Two distinct executable names and inventory entries still reach one inode.
    for variant in ["_forever_", "_classic_"]:
        monkeypatch.setenv("GAME_EXE", str(folder / variant / "Wow.exe"))
        with casc.session("wine", "", home):
            with (
                pytest.raises(SetupError, match="in use"),
                casc.lease(data, writing=True),
            ):
                pass
    with casc.lease(data, writing=True):
        pass


@pytest.mark.parametrize("runner_key", ["", "battlenet"])
def test_unmanaged_launcher_rejects_read_only_store_before_wine(home, runner_key):
    casc.GAME.mkdir()
    data = casc.GAME / "Data"
    data.mkdir()
    _install(home, "Title", data)
    with (
        patch.object(casc, "_writable", return_value=False),
        pytest.raises(SetupError, match="read-only"),
        casc.session("wine", runner_key, home),
    ):
        pass


def test_missing_mount_and_escaping_link_do_not_trigger_fresh_install(home):
    _install(home, "Title", casc.GAME / "Data")
    with pytest.raises(SetupError, match="mount"), casc.session("wine", "", home):
        pass
    casc.GAME.mkdir()
    (casc.GAME / "Data").symlink_to(home.parent)
    with pytest.raises(SetupError, match="path"), casc.session("wine", "", home):
        pass


def test_new_battlenet_install_and_unrelated_games_do_not_require_store(
    home, monkeypatch
):
    with casc.session("wine", "battlenet", home):
        pass
    _install(home, "Offline", home / "missing")
    monkeypatch.setenv("GAME_EXE", "/opt/game/other.exe")
    for runner, key in [("wine", ""), ("wine", "ea-app"), ("linux", "steam")]:
        with casc.session(runner, key, home):
            pass


def test_low_space_fails_before_launcher_is_started(home, monkeypatch):
    data = home / "data"
    data.mkdir()
    _install(home, "Title", data)
    monkeypatch.setattr(casc, "RESERVE", 2**64)
    with (
        patch.object(bootstrap, "prepare", side_effect=AssertionError),
        pytest.raises(SetupError, match="space"),
    ):
        bootstrap.session("wine", home)


def test_missing_data_directory_cannot_be_mistaken_for_a_new_install(home):
    folder = home / "Games" / "Offline"
    folder.mkdir(parents=True)
    (folder / ".build.info").write_text("Active!DEC:1\n1")
    with (
        pytest.raises(SetupError, match="mount"),
        casc.session("wine", "battlenet", home),
    ):
        pass


def test_new_battlenet_install_checks_free_space_before_downloading(home, monkeypatch):
    monkeypatch.setattr(casc, "RESERVE", 2**64)
    with (
        pytest.raises(SetupError, match="space"),
        casc.session("wine", "battlenet", home),
    ):
        pass
