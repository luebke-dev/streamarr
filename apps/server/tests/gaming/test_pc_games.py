"""Standalone PC games share the runner entrypoint with managed launchers."""

import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from streamarr.integrations.launchers import (
    bootstrap,
    managed,
    pc,
    private_data,
    proton,
)
from streamarr.integrations.launchers.install import SetupError


@pytest.mark.parametrize("runner", ["linux", "wine"])
def test_working_directory_allows_nested_executables(tmp_path, runner, monkeypatch):
    folder = tmp_path / "Game with spaces"
    exe = folder / "bin/play.exe"
    exe.parent.mkdir(parents=True)
    exe.touch()
    command = (["wine"] if runner == "wine" else []) + [str(exe), "one argument"]
    assert managed.working_directory(command, runner, tmp_path) == exe.parent
    monkeypatch.setenv("GAME_WORKING_DIR", str(folder))
    assert managed.working_directory(command, runner, tmp_path) == folder
    for invalid in ("bin", str(folder / "missing")):
        monkeypatch.setenv("GAME_WORKING_DIR", invalid)
        with pytest.raises(SetupError):
            managed.working_directory(command, runner, tmp_path)


def test_working_copy_private_bounded_without_copying_assets(tmp_path, monkeypatch):
    install = tmp_path / "Game"
    install.mkdir()
    for name in ("play.EXE", "profile.ini", "assets.bin", "test.dll"):
        (install / name).write_bytes(b"fixture")
    (install / "data").mkdir()
    first, second = tmp_path / "one", tmp_path / "two"
    first.mkdir()
    second.mkdir()
    monkeypatch.setenv("STREAMARR_GAME_WORKSPACE", "1")
    exe = install / "play.EXE"
    with pytest.raises(SetupError, match="read-only"):
        managed.working_directory([str(exe)], "linux", first)
    monkeypatch.setattr(os, "statvfs", lambda _: SimpleNamespace(f_flag=os.ST_RDONLY))
    for player in first, second:
        command = ["wine", str(exe), "-option"]
        folder = managed.working_directory(command, "wine", player)
        assert folder.parent == player
        assert command == ["wine", str(folder / exe.name), "-option"]
        assert (folder / "assets.bin").readlink() == install / "assets.bin"
        assert (folder / "data").readlink() == install / "data"
        assert not (folder / "test.dll").is_symlink()
        assert (folder / "profile.ini").read_bytes() == b"fixture"
        (folder / "profile.ini").write_bytes(b"private")
        assert managed.working_directory([str(exe)], "linux", player) == folder
        assert (folder / "profile.ini").read_bytes() == b"private"
        assert (install / "profile.ini").read_bytes() == b"fixture"
    (folder / exe.name).unlink()
    (folder / exe.name).symlink_to(tmp_path / "other")
    with pytest.raises(SetupError, match="conflicting"):
        managed.working_directory([str(exe)], "linux", second)
    assert not (tmp_path / "other").exists()
    monkeypatch.setattr(private_data, "MAX_BYTES", 1)
    with pytest.raises(SetupError, match="limit"):
        managed.working_directory([str(exe)], "linux", first)


def test_refuse_source_symlink_and_nested_working_copy(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    source = tmp_path / "games"
    source.mkdir()
    link = source / "data"
    link.symlink_to(home)
    monkeypatch.setattr(os, "statvfs", lambda _: SimpleNamespace(f_flag=os.ST_RDONLY))
    with pytest.raises(SetupError, match="Unsupported"):
        pc.prepare_workspace(source, home)
    with pytest.raises(SetupError):
        pc.prepare_workspace(tmp_path, home)


def test_native_driver_detection_is_opt_in(monkeypatch):
    monkeypatch.delenv("DXVK_ENABLE_NVAPI", raising=False)
    monkeypatch.delenv("DXVK_CONFIG", raising=False)
    monkeypatch.delenv("DXVK_NVAPI_DRIVER_VERSION", raising=False)
    with patch.object(
        Path, "read_text", return_value="NVIDIA UNIX Driver 580.95.05"
    ) as read:
        pc.configure_nvapi()
        read.assert_not_called()
        monkeypatch.setenv("DXVK_ENABLE_NVAPI", "1")
        pc.configure_nvapi()
        assert os.environ["DXVK_NVAPI_DRIVER_VERSION"] == "58095"
        assert "hideNvidiaGpu" in os.environ["DXVK_CONFIG"]
        monkeypatch.setenv("DXVK_NVAPI_DRIVER_VERSION", "47020")
        pc.configure_nvapi()
        assert os.environ["DXVK_NVAPI_DRIVER_VERSION"] == "47020"


def test_proton_game_passes_arguments_and_working_dir_literally(tmp_path, monkeypatch):
    exe = tmp_path / "game.exe"
    exe.touch()
    monkeypatch.setenv("GAME_EXE", str(exe))
    monkeypatch.setenv("GAME_ARGS", "'a b' ';uname'")
    monkeypatch.setenv("STREAMARR_GE_PROTON", "1")
    with patch.object(proton, "run_game", return_value=0) as run:
        assert bootstrap.session("linux", tmp_path) == 0
    run.assert_called_once_with([str(exe), "a b", ";uname"], tmp_path, cwd=tmp_path)
