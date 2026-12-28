"""Run the same manager/runner protocol used by the packaged PC agent."""

import errno
import hashlib
import json
import os
import time
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest

from streamarr.integrations.launchers import managed as runner
from streamarr.integrations.launchers import pc, private_data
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
    monkeypatch.setattr(
        os,
        "statvfs",
        lambda _: SimpleNamespace(
            f_flag=os.ST_RDONLY,
            f_bavail=1024**2,
            f_blocks=1024**2,
            f_bfree=1024**2,
            f_frsize=4096,
        ),
    )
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
    cwd = runner.working_directory(command, "wine", player)
    assert Path(command[1]) == cwd / "bin/play.exe"
    assert (cwd / "asset.bin").samefile(target / "asset.bin")
    assert (cwd / "game-data/game.ini").stat().st_mode & 0o777 == 0o600
    return cwd


def test_wine_package_must_match_the_reviewed_build(isolated, monkeypatch):
    policy = _version(isolated, b"fixture")
    policy["wine"] = {
        "STREAMARR_WINE_VERSION": "11.16-staging",
        "STREAMARR_RUNTIME_PACKAGE": "b" * 64,
    }
    target = isolated / policy["attempt"]
    (runner.CONTROL / "policy.json").write_text(json.dumps(policy))
    with pytest.raises(SetupError, match="Wine runtime"):
        runner._policy("wine", target)
    for key, value in policy["wine"].items():
        monkeypatch.setenv(key, value)
    assert runner._policy("wine", target) == policy
    monkeypatch.setenv("STREAMARR_WINE_VERSION", "11.23")
    with pytest.raises(SetupError, match="Wine runtime"):
        runner._policy("wine", target)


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


def test_only_the_approved_proton_program_runs_directly_and_propagates_exit(
    monkeypatch, isolated
):
    program = isolated / "package" / "setup.exe"
    program.write_bytes(b"MZsetup")
    command = ["umu-run", str(program), "path with spaces", "one"]
    expected = [
        "umu-run",
        "Z:" + str(program).replace("/", "\\"),
        "path with spaces",
        "one",
    ]
    operation = {
        "executable": "setup.exe",
        "working": "",
        "arguments": command[2:],
        "sha256": hashlib.sha256(program.read_bytes()).hexdigest(),
    }
    run = Mock(side_effect=runner.subprocess.CalledProcessError(20, expected))
    monkeypatch.setattr(runner.subprocess, "run", run)
    with pytest.raises(runner.subprocess.CalledProcessError) as error:
        runner.execute(runner.PACKAGE, operation, "proton")
    assert error.value.returncode == 20
    assert run.call_args.args[0] == expected and run.call_args.kwargs["check"]
    assert runner._direct("proton", command) == expected
    assert command[1] == str(program)
    for runtime in ("wine", "linux"):
        assert runner._direct(runtime, command) == command


@pytest.mark.parametrize("phase", ["setup", "test", "play"])
def test_proton_rechecks_approved_packages_and_limits_the_runtime_mounts(
    monkeypatch, isolated, phase
):
    config = _version(isolated, b"game")
    target = Path("/streamarr/builds") / config["attempt"]
    monkeypatch.setenv("STREAMARR_BUILD_TARGET", str(target))
    monkeypatch.setenv("STREAMARR_BUILD_PHASE", phase)
    monkeypatch.setenv("PRESSURE_VESSEL_FILESYSTEMS_RO", "original")
    monkeypatch.delenv("PRESSURE_VESSEL_FILESYSTEMS_RW", raising=False)
    pins = {
        "STREAMARR_GE_PROTON": "1",
        "STREAMARR_PROTON_VERSION": "10-28",
        "STREAMARR_PROTON_PACKAGE": "1" * 64,
        "STREAMARR_RUNTIME_PACKAGE": "2" * 64,
    }
    for key, value in pins.items():
        monkeypatch.setenv(key, value)
    config.update(runner="proton", proton=pins)
    (runner.CONTROL / "policy.json").write_text(json.dumps(config))
    env = Mock(return_value=nullcontext({}))
    monkeypatch.setattr(runner.proton, "environment", env)
    monkeypatch.setattr(runner, "working_directory", Mock(return_value=target))
    args = [str((runner.PACKAGE if phase == "setup" else target) / "play.exe")]

    def check(cmd, *args_for_phase, **kwargs):
        if phase == "setup":
            assert args_for_phase == ("proton",)
        elif phase == "test":
            assert args_for_phase == (target,)
        else:
            assert kwargs["cwd"] == target
        assert cmd == ["umu-run", *args]
        assert os.environ["PRESSURE_VESSEL_FILESYSTEMS_RO"] == str(
            runner.PACKAGE if phase == "setup" else target
        )
        assert os.environ["PRESSURE_VESSEL_FILESYSTEMS_RW"] == (
            str(target) if phase == "setup" else ""
        )
        return SimpleNamespace(returncode=7) if phase == "play" else 7

    monkeypatch.setattr(runner, "setup", check)
    monkeypatch.setattr(runner, "test_launch", check)
    monkeypatch.setattr(runner.subprocess, "run", check)
    assert runner.proton_session(args, isolated) == 7
    assert os.environ["PRESSURE_VESSEL_FILESYSTEMS_RO"] == "original"
    assert "PRESSURE_VESSEL_FILESYSTEMS_RW" not in os.environ
    monkeypatch.setenv("STREAMARR_RUNTIME_PACKAGE", "a" * 64)
    with pytest.raises(SetupError, match="changed"):
        runner.proton_session(args, isolated)
    env.assert_called_once()


def test_windows_test_requires_the_reviewed_image_in_the_child_tree_for_five_seconds(
    monkeypatch, isolated
):
    exe = isolated / "Demo.exe"
    exe.write_bytes(b"MZmock")
    info = exe.stat()
    device = f"{os.major(info.st_dev):02x}:{os.minor(info.st_dev):02x}"
    monkeypatch.setattr(runner, "_PROC", isolated)
    marker = isolated / "marker"
    monkeypatch.setattr(runner, "TEST_MARKER", marker)
    children = isolated / "14/task/14"
    children.mkdir(parents=True)
    child = isolated / "15"
    child.mkdir()
    (child / "comm").write_text("demo.exe\n")

    def image(offset=0, inode=info.st_ino):
        (child / "maps").write_text(
            f"00400000-00402000 r--p {offset:08x} {device} {inode} Z:\\demo.exe\n"
        )

    image()
    (children / "children").write_text("")
    now = [0.0]
    monkeypatch.setattr(runner, "time", SimpleNamespace(monotonic=lambda: now[0]))

    def poll(timeout):
        now[0] += timeout
        if now[0] == 7:
            # The wrapper survived five seconds. The reviewed game is still outside its process tree.
            assert not marker.exists()
            image(inode=info.st_ino + 1)
            (children / "children").write_text("15")
        if now[0] == 13:
            assert not marker.exists()
            image(offset=4096)
        if now[0] == 19:
            assert not marker.exists()
            image()
        if now[0] == 24:
            assert not marker.exists()
        if now[0] == 24.5:
            assert marker.is_file()
            (child / "maps").unlink()
        if now[0] == 25:
            assert not marker.exists()
            return 31
        raise runner.subprocess.TimeoutExpired("umu-run", timeout)

    assert runner._check_windows_game(SimpleNamespace(pid=14, wait=poll), exe) == 31
    assert not marker.exists()


def _with_private_data(tmp):
    policy = _version(tmp, b"fixture")
    data = tmp / policy["attempt"] / "game-data"
    options = data / "Defaults/Graphics"
    options.mkdir(parents=True)
    (options / "device.xml").write_bytes(b"first")
    (data / "player.dat").write_bytes(b"1234")
    return {
        **policy,
        "writable": ["game-data/Defaults", "game-data/player.dat"],
        "writable_bytes": 9,
    }, data


def test_private_data_is_seeded_once_for_each_player_even_with_no_reflink(
    isolated, monkeypatch
):
    policy, data = _with_private_data(isolated)
    no_clone = Mock(side_effect=OSError(errno.EXDEV, "Separate volumes"))
    monkeypatch.setattr(private_data.fcntl, "ioctl", no_clone)
    one = isolated / "host"
    folder = _play(one, policy, monkeypatch) / "game-data"
    assert no_clone.call_count == 2
    option = "Defaults/Graphics/device.xml"
    assert (folder / option).read_bytes() == b"first"
    assert not (folder / option).samefile(data / option)
    assert (folder / "player.dat").stat().st_mode & 0o777 == 0o600
    (folder / option).unlink()
    (folder / "player.dat").write_bytes(b"user config")
    (folder / "Defaults/new.xml").write_text("extra")
    monkeypatch.setenv("STREAMARR_MOD_GENERATION", str(uuid4()))
    assert _play(one, policy, monkeypatch) == folder.parent
    assert no_clone.call_count == 2
    assert not (folder / option).exists()
    assert (folder / "player.dat").read_bytes() == b"user config"
    assert (folder / "Defaults/new.xml").read_text() == "extra"
    another = _play(isolated / "second", policy, monkeypatch) / "game-data"
    for other in (another, data):
        assert (other / option).read_bytes() == b"first"
        assert (other / "player.dat").read_bytes() == b"1234"
        assert not (other / "Defaults/new.xml").exists()


@pytest.mark.parametrize(
    "reason", ["full", "wrong_size", "module", "link", "missing", "io", "outside"]
)
def test_failed_first_seed_never_exposes_partial_workspace(
    isolated, monkeypatch, reason
):
    policy, data = _with_private_data(isolated)
    player = isolated / "host"
    if reason == "wrong_size":
        policy["writable_bytes"] = 18
    elif reason == "full":
        monkeypatch.setattr(
            pc.shutil,
            "disk_usage",
            lambda _: SimpleNamespace(free=private_data.RESERVE + 8),
        )
    elif reason == "module":
        (data / "player.dat").write_bytes(b"MZ!!")
    elif reason == "link":
        (data / "Defaults/link").symlink_to(data / "player.dat")
    elif reason == "io":
        monkeypatch.setattr(
            private_data.fcntl, "ioctl", Mock(side_effect=OSError(errno.ENOSPC, "full"))
        )
    elif reason == "outside":
        policy["writable"] = ["../other"]
    else:
        policy["writable"].append("missing")
    with pytest.raises((SetupError, OSError)):
        _play(player, policy, monkeypatch)
    assert not list(player.glob(".streamarr-game-*"))
    assert not list(player.glob("tmp*"))
    assert (data / "Defaults/Graphics/device.xml").read_bytes() == b"first"


def test_seed_limit_covers_multiple_selections_and_config_files(isolated, monkeypatch):
    policy, _ = _with_private_data(isolated)
    monkeypatch.setattr(private_data, "MAX_BYTES", 10)
    with pytest.raises(SetupError, match="working copy limit"):
        _play(isolated / "second", policy, monkeypatch)
    with pytest.raises(ValueError, match="writable_limit"):
        private_data.validate(
            ["data"],
            [
                {"path": "data/a", "kind": "data", "size": 6},
                {"path": "data/b", "kind": "data", "size": 5},
            ],
        )
