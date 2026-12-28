"""Run the same manager/runner protocol used by the packaged PC agent."""

import hashlib
import json
import os
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest

from streamarr.integrations.launchers import managed as runner
from streamarr.integrations.launchers import pc
from streamarr.integrations.launchers.install import SetupError


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    for directory, key in (
        ("control", "CONTROL"),
        ("reports", "REPORTS"),
        ("package", "PACKAGE"),
    ):
        path = tmp_path / directory
        path.mkdir()
        monkeypatch.setattr(runner, key, path)
    monkeypatch.setattr(os, "statvfs", lambda _: SimpleNamespace(f_flag=os.ST_RDONLY))
    for player in ["host", "second", "guest1", "guest2", "guest3"]:
        (tmp_path / player).mkdir()
    monkeypatch.setenv("STREAMARR_BUILD_STAMP", "a" * 64)
    monkeypatch.setenv("STREAMARR_BUILD_PHASE", "play")
    monkeypatch.setenv("STREAMARR_BUILD_PIN", "sha256:" + "a" * 64)
    monkeypatch.setenv("STREAMARR_BUILD_INSTANCE", "1" * 16)
    return tmp_path


def _version(home, data):
    target = home / str(uuid4())
    target.mkdir()
    (target / "asset.bin").write_bytes(data)
    (target / "bin").mkdir()
    (target / "bin/play.exe").write_bytes(b"MZ" + data)
    (target / "game-data").mkdir()
    (target / "game-data/game.ini").write_bytes(data)
    (target / "game-data/game.ini").chmod(0o444)
    return {
        "stamp": "a" * 64,
        "attempt": target.name,
        "image": "wine:test",
        "runner": "wine",
        "workspace": True,
        "runner_pin": "sha256:" + "a" * 64,
        "main": {
            "executable": "bin/play.exe",
            "arguments": [],
            "working": "",
            "sha256": hashlib.sha256(b"MZ" + data).hexdigest(),
        },
        "initialize": [],
        "saves": ["game-data/saves"],
        "mods": ["game-data/Mods"],
    }


def _play(player, policy, monkeypatch):
    target = player.parent / policy["attempt"]
    monkeypatch.setenv("STREAMARR_BUILD_TARGET", str(target))
    monkeypatch.setenv("GAME_WORKING_DIR", str(target))
    (runner.CONTROL / "policy.json").write_text(json.dumps(policy))
    command = ["wine", str(target / "bin/play.exe")]
    cwd = pc.working_directory(command, "wine", player)
    assert Path(command[1]) == cwd / "bin/play.exe"
    assert (cwd / "asset.bin").samefile(target / "asset.bin")
    assert (cwd / "game-data/game.ini").stat().st_mode & 0o777 == 0o600
    return cwd


def test_private_changes_survive_restart_and_rollback_but_never_cross_players(
    isolated, monkeypatch
):
    first, second = isolated / "host", isolated / "second"
    v1 = _version(isolated, b"old")
    v2 = _version(isolated, b"new")
    a, b = (_play(player, v1, monkeypatch) for player in [first, second])
    for path in [
        "game-data/Mods/mod.bin",
        "game-data/saves/data.bin",
        "game-data/game.ini",
    ]:
        (a / path).write_bytes(b"first")
        (b / path).write_bytes(b"second")
    assert (
        _play(first, v1, monkeypatch) / "game-data/Mods/mod.bin"
    ).read_bytes() == b"first"
    updated = _play(first, v2, monkeypatch)
    assert (updated / "game-data/saves/data.bin").read_bytes() == b"first"
    assert (updated / "bin/play.exe").read_bytes() == b"MZnew"
    assert not (updated / "game-data/Mods/mod.bin").exists()
    assert (_play(first, v1, monkeypatch) / "bin/play.exe").read_bytes() == b"MZold"
    monkeypatch.setenv("STREAMARR_MOD_GENERATION", str(uuid4()))
    reset = _play(first, v1, monkeypatch)
    assert not (reset / "game-data/Mods/mod.bin").exists()
    assert (reset / "game-data/saves/data.bin").read_bytes() == b"first"
    assert (b / "game-data/Mods/mod.bin").read_bytes() == b"second"
    assert (b / "game-data/saves/data.bin").read_bytes() == b"second"
    assert (isolated / v1["attempt"] / "game-data/game.ini").read_bytes() == b"old"
    assert not (isolated / v1["attempt"] / "game-data/Mods").exists()


def test_four_distinct_couch_homes_use_one_asset(isolated, monkeypatch):
    policy = _version(isolated, b"fixture")
    screens = [
        _play(isolated / p, policy, monkeypatch)
        for p in ["host", "guest1", "guest2", "guest3"]
    ]
    for player, folder in enumerate(screens):
        (folder / "game-data/saves/data").write_text(str(player))
    assert [
        (folder / "game-data/saves/data").read_text() for folder in screens
    ] == list("0123")
    assert len({(folder / "asset.bin").stat().st_ino for folder in screens}) == 1


def test_execute_only_approved_dependency_once_with_no_shell(isolated, monkeypatch):
    payload = b"MZdependencies"
    (runner.PACKAGE / "setup.exe").write_bytes(payload)
    policy = _version(isolated, b"test")
    monkeypatch.setenv("STREAMARR_BUILD_TARGET", str(isolated / policy["attempt"]))
    op = {k: policy[k] for k in ("runner", "attempt", "image", "stamp")}
    op.update(
        executable="setup.exe",
        session_id="1" * 16,
        runner_pin=policy["runner_pin"],
        arguments=["one argument"],
        working="",
        sha256=hashlib.sha256(payload).hexdigest(),
        expires=time.time() + 300,
    )
    used = set()
    run = Mock()
    monkeypatch.setattr(runner.subprocess, "run", run)
    assert runner.run_once(policy, used) is None

    def write(value, key):
        (runner.CONTROL / "next.json").write_text(
            json.dumps({"operation": value, "approval": key})
        )

    approval = runner.operation_key(op)
    write(op, approval)
    assert runner.run_once(policy, used) == approval
    assert runner.run_once(policy, used) is None
    assert run.call_args.args[0] == [
        "wine",
        str(runner.PACKAGE / "setup.exe"),
        "one argument",
    ]
    assert not run.call_args.kwargs.get("shell")
    for changes in [
        {"expires": 0},
        {"runner_pin": "sha256:" + "b" * 64},
        {"session_id": "2" * 16},
        {"runner": "linux"},
        {"attempt": str(uuid4())},
        {"stamp": "b" * 64},
    ]:
        altered = {**op, **changes}
        write(altered, runner.operation_key(altered))
        with pytest.raises(SetupError):
            runner.run_once(policy, used)
    write({**op, "arguments": ["two"]}, approval)
    with pytest.raises(SetupError):
        runner.run_once(policy, used)
    write(op, approval)
    (runner.PACKAGE / "setup.exe").write_bytes(b"MZchanged")
    with pytest.raises(SetupError):
        runner.run_once(policy, set())
    run.assert_called_once()


@pytest.mark.parametrize(
    "name",
    [
        "cmd.exe",
        "/opt/app",
        "../game",
        "sub/sh",
        "evil.bat",
        "powershell.exe",
        "sudo",
        "runas.exe",
    ],
)
def test_block_unreviewable_steps(name):
    with pytest.raises(ValueError):
        runner.validate_command(name, [], "")


def test_runtime_identity_and_reviewed_player_program_are_checked_again(
    isolated, monkeypatch
):
    policy = _version(isolated, b"data")
    player = isolated / "host"
    with pytest.raises(SetupError):
        _play(player, {**policy, "runner_pin": "sha256:" + "2" * 64}, monkeypatch)
    for change in ({"working": "bin"}, {"arguments": ["other"]}, {"sha256": "0" * 64}):
        with pytest.raises(SetupError):
            _play(player, {**policy, "main": {**policy["main"], **change}}, monkeypatch)
    assert not list(player.iterdir())


def test_launch_health_does_not_pass_for_a_crash_or_remain_when_the_game_stops(
    isolated, monkeypatch
):
    marker = isolated / "ready"
    monkeypatch.setattr(runner, "TEST_MARKER", marker)
    process = Mock()
    process.__enter__ = Mock(return_value=process)
    process.__exit__ = Mock(return_value=False)
    monkeypatch.setattr(runner.subprocess, "Popen", Mock(return_value=process))
    process.wait.return_value = 42
    assert runner.test_launch(["fixture"], isolated) == 42
    assert not marker.exists()

    def alive(timeout=None):
        if timeout:
            assert not marker.exists()
            raise runner.subprocess.TimeoutExpired("fixture", timeout)
        assert marker.exists()
        return 0

    process.wait.side_effect = alive
    assert runner.test_launch(["fixture"], isolated) == 0
    assert not marker.exists()
