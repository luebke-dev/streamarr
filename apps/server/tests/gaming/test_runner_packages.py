"""Server-scoped runner cache. Only generated files and test signing identities."""

import asyncio
import hashlib
import threading
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock, patch

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, utils
from fastapi import HTTPException

from streamarr.integrations.launchers import proton, startup
from streamarr.integrations.launchers.catalog import runner_image
from streamarr.integrations.launchers.install import SetupError
from streamarr.integrations.launchers.recipes import Installer
from streamarr.integrations.runner_packages import archives, cache, cores, download
from streamarr.modules.gaming.services import runner_packages as runner


def package(data: bytes):
    return Installer(
        "https://example.org/program",
        hashlib.sha256(data).hexdigest(),
        "tool",
        ("program",),
    )


def test_simultaneous_starts_only_download_once_and_leave_previous_versions(
    tmp_path, monkeypatch
):
    first, second = package(b"first"), package(b"second")
    hits = []
    barrier = threading.Barrier(6)

    def stage(spec, dest):
        hits.append(spec)
        dest.write_bytes(b"first" if spec == first else b"second")
        time.sleep(0.03)

    monkeypatch.setattr(cache, "download", stage)

    def start(_):
        barrier.wait(timeout=10)
        return cache.acquire(first, tmp_path)

    with ThreadPoolExecutor(max_workers=6) as pool:
        assert set(pool.map(start, range(6))) == {first.sha256}
    assert hits == [first]
    folder = tmp_path / first.sha256
    assert (folder / first.filename).stat().st_mode & 0o222 == 0
    assert cache.acquire(second, tmp_path) == second.sha256
    assert (folder / first.filename).read_bytes() == b"first"
    assert hits == [first, second]


def test_atomic_recovery_throttles_failed_retries_and_keeps_good_packages(
    tmp_path, monkeypatch
):
    first, second = package(b"ok"), package(b"upgrade")

    def fixture(spec, dest):
        dest.write_bytes(b"ok" if spec == first else b"broken")

    downloader = Mock(side_effect=fixture)
    monkeypatch.setattr(cache, "download", downloader)
    good = tmp_path / cache.acquire(first, tmp_path)
    stale = tmp_path / (second.sha256 + ".partial")
    stale.mkdir()
    (stale / "incomplete").write_bytes(b"partial")
    with pytest.raises(SetupError, match="changed"):
        cache.acquire(second, tmp_path)
    assert not stale.exists() and not (tmp_path / second.sha256).exists()
    with pytest.raises(SetupError, match="recently"):
        cache.acquire(second, tmp_path)
    assert downloader.call_count == 2
    assert cache.acquire(first, tmp_path) == first.sha256
    assert (good / first.filename).read_bytes() == b"ok"
    monkeypatch.setattr(cache, "_RETRY_AFTER", 0)
    downloader.side_effect = lambda _, dest: dest.write_bytes(b"upgrade")
    assert cache.acquire(second, tmp_path) == second.sha256


def test_transient_error_retries_without_reusing_partial_data(tmp_path):
    with (
        patch.object(
            download,
            "_attempt",
            side_effect=[TimeoutError(), ConnectionResetError(), None],
        ) as attempt,
        patch.object(download.time, "sleep") as pause,
    ):
        download.download(package(b"test"), tmp_path / "payload")
    assert attempt.call_count == 3
    assert [c.args for c in pause.call_args_list] == [(1,), (2,)]


def test_symlinks_and_unsafe_archives_cannot_be_published(tmp_path):
    target = tmp_path / "original"
    target.write_text("unchanged")
    spec = package(b"fixture")
    lock = tmp_path / (spec.sha256 + ".lock")
    lock.symlink_to(target)
    with pytest.raises(OSError):
        cache.acquire(spec, tmp_path)
    archive = tmp_path / "test.zip"
    folder = tmp_path / "extracted"
    folder.mkdir()
    with zipfile.ZipFile(archive, "w") as fixture:
        fixture.writestr("../original", b"unsafe")
    with pytest.raises(SetupError):
        archives._unpack_zip(archive, folder)
    assert target.read_text() == "unchanged"


def test_core_must_have_the_expected_name_and_valid_build_signature(
    tmp_path, monkeypatch
):
    key = ec.generate_private_key(ec.SECP256R1())
    public = key.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    monkeypatch.setattr(cores, "_KEYS", [public.hex()])
    spec = cores.Core("fixture")
    assert spec.key != cores.Core("fixture", version="2").key
    name = spec.filename.encode()
    data = b"simulated core"
    message = (
        b"RACSIG01"
        + hashlib.sha256(public).digest()[:8]
        + (1).to_bytes(8, "big")
        + hashlib.sha256(data).digest()
        + bytes([len(name)])
        + name
    )
    r, s = utils.decode_dss_signature(key.sign(message, ec.ECDSA(hashes.SHA256())))
    signed = message + r.to_bytes(32, "big") + s.to_bytes(32, "big")
    with pytest.raises(SetupError):
        cores.signed_digest(signed, "different.so")
    with pytest.raises(SetupError):
        cores.signed_digest(signed[:-1], spec.filename)

    def download_fixture(source, dest, *_):
        if source.url.endswith(".sig"):
            dest.write_bytes(signed)
        else:
            with zipfile.ZipFile(dest, "w") as fixture:
                fixture.writestr(spec.filename, data)
                fixture.writestr("unused.so", b"not installed")

    with patch.object(cores, "download", side_effect=download_fixture) as fetch:
        assert cache.acquire(spec, tmp_path) == spec.key
        assert cache.acquire(spec, tmp_path) == spec.key
        assert fetch.call_count == 2
    assert {p.name for p in (tmp_path / spec.key).iterdir()} == {
        spec.filename,
        "release.sig",
    }


def test_package_selection_does_not_change_default_or_unknown_runners():
    assert not runner.required("linux", "pc", {"GAME_EXE": "/games/title"})
    assert not runner.required("wine", "pc", {"GAME_EXE": "/games/demo.exe"})
    assert not runner.required(None, "ps2", {"RETRO_CORE": "custom"})
    env = {}
    assert not runner.required("retro", "n64", env)
    assert env["RETRO_CORE"] == "mupen64plus_next"
    for console in ("xboxone", "xboxseries"):
        env = {}
        assert (
            runner.required("xvalkyrie", console, env)["STREAMARR_RUNNER_PACKAGE"]
            == archives.PROGRAMS["xvalkyrie"]
        )
        assert env["STREAMARR_CONSOLE"] == console
    assert runner.required("retro", "ps2", {})[
        "STREAMARR_RUNNER_PACKAGE"
    ] == cores.Core("pcsx2")
    with pytest.raises(HTTPException):
        runner.required("retro", None, {"RETRO_CORE": "not-in-catalog"})
    with pytest.raises(HTTPException):
        runner.required("xvalkyrie", None, {})


async def test_proton_only_for_managed_steam_or_a_standalone_windows_game(monkeypatch):
    env = {"STREAMARR_GE_PROTON": "1"}
    config = {"docker_image": runner_image("linux")}
    monkeypatch.setattr(runner, "acquire", runner.package_key)
    steam = await runner.prepare(config, env | {"STREAMARR_LAUNCHER": "steam"})
    assert (
        steam["STREAMARR_PROTON_PACKAGE"]
        == archives.PROTON_PACKAGES[proton.DEFAULT][0].sha256
    )
    assert "STREAMARR_RUNTIME_PACKAGE" not in steam
    game = await runner.prepare(config, env | {"GAME_EXE": "/game/demo.EXE"})
    assert (
        game["STREAMARR_RUNTIME_PACKAGE"]
        == archives.PROTON_PACKAGES[proton.DEFAULT][1].sha256
    )
    assert game["STREAMARR_PROTON_PACKAGE"] == steam["STREAMARR_PROTON_PACKAGE"]
    assert "STREAMARR_RUNNER_PACKAGE" not in game
    for extra in ({}, {"STREAMARR_LAUNCHER": "itchio"}, {"GAME_EXE": "/game/linux"}):
        with pytest.raises(HTTPException):
            await runner.prepare(config, env | extra)
    with pytest.raises(HTTPException):
        await runner.prepare(
            config | {"state_scope": "user"}, env | {"GAME_EXE": "/game/demo.exe"}
        )


def test_steam_drops_only_its_own_link_when_disabled(tmp_path):
    proton.expose_to_steam(tmp_path)
    proton.expose_to_steam(tmp_path)
    tool = tmp_path / "compatibilitytools.d" / proton.DEFAULT.ge
    assert tool.readlink() == proton.DEFAULT.tool
    proton.expose_to_steam(tmp_path, enabled=False)
    assert not tool.is_symlink()
    tool.symlink_to(tmp_path / "own-tool")
    proton.expose_to_steam(tmp_path, enabled=False)
    assert tool.readlink() == tmp_path / "own-tool"


def test_user_compatibility_tool_is_never_replaced(tmp_path):
    own = tmp_path / "compatibilitytools.d" / proton.DEFAULT.ge
    own.mkdir(parents=True)
    (own / "notice").write_text("private")
    with pytest.raises(SetupError):
        proton.expose_to_steam(tmp_path)
    assert (own / "notice").read_text() == "private"


def test_only_current_sanitized_steam_events_and_real_windows_can_dismiss_loading(
    tmp_path,
):
    log = tmp_path / "bootstrap_log.txt"
    log.write_text("private text Downloading update (1024 of 2048 KB)\n")
    assert startup._steam_status(log, 0) == "Updating Steam · 50% · 1 / 2 MiB"
    assert startup._steam_status(log, log.stat().st_mtime_ns + 1) == "Starting Steam…"
    log.write_text("Downloading update (20 of 0 KB)\nDo not show this string")
    assert startup._steam_status(log, 0) == "Starting Steam…"
    tree = {"nodes": [{"pid": 213}, {"pid": 432, "visible": False}]}
    assert not startup._window_ready(tree, 213)
    tree["floating_nodes"] = [{"pid": 432, "visible": True}]
    assert startup._window_ready(tree, 213)


@pytest.mark.parametrize("build", list(proton.BUILDS.values()))
async def test_fixed_proton_and_runtime_pair_is_versioned_per_server(
    monkeypatch, build
):
    from streamarr.modules.gaming.services.runner_catalog import runner_manifest

    manifest = runner_manifest("linux")
    assert build.version in manifest["proton_versions"]
    assert manifest["default_proton"] == proton.DEFAULT.version
    config = {"docker_image": runner_image("linux")}
    monkeypatch.setattr(runner, "acquire", runner.package_key)
    env = {"STREAMARR_GE_PROTON": "1", "STREAMARR_PROTON_VERSION": build.version}
    game = await runner.prepare(config, env | {"GAME_EXE": "/game/sample.exe"})
    tool, runtime = archives.PROTON_PACKAGES[build]
    assert game["STREAMARR_PROTON_PACKAGE"] == tool.sha256
    assert game["STREAMARR_RUNTIME_PACKAGE"] == runtime.sha256
    assert tool.executables == (build.ge + "/proton",)
    assert runtime.executables == (build.runtime + "/_v2-entry-point",)
    assert build.umu in runtime.url
    with pytest.raises(HTTPException) as exc:
        await runner.prepare(config, env | {"STREAMARR_PROTON_VERSION": "../custom"})
    assert exc.value.status_code == 422


def test_switching_steam_build_only_removes_streamarr_links(tmp_path, monkeypatch):
    folder = tmp_path / "compatibilitytools.d"
    folder.mkdir()
    other = folder / "user-tool"
    other.symlink_to(tmp_path / "hand-picked")
    for build in proton.BUILDS.values():
        monkeypatch.setenv("STREAMARR_PROTON_VERSION", build.version)
        proton.expose_to_steam(tmp_path)
        assert sorted(folder.iterdir()) == sorted([other, folder / build.ge])
        assert (folder / build.ge).readlink() == build.tool
    proton.expose_to_steam(tmp_path, enabled=False)
    assert list(folder.iterdir()) == [other]


async def test_completed_installer_task_is_consumed_and_next_launch_rechecks_files(
    monkeypatch,
):
    spec = package(b"reviewed release")
    acquire = Mock(
        side_effect=[spec.sha256, SetupError("package changed"), spec.sha256]
    )
    monkeypatch.setattr(runner, "acquire", acquire)
    for result in ("success", "changed", "success"):
        if result == "changed":
            with pytest.raises(SetupError, match="package changed"):
                await runner.stage_packages({"runtime": spec})
        else:
            await runner.stage_packages({"runtime": spec})
        assert spec.sha256 not in runner._pending
    assert acquire.call_count == 3


def test_new_loop_cannot_inherit_a_package_task_left_for_retry(monkeypatch):
    spec = package(b"retry after loop shutdown")
    acquire = Mock(return_value=spec.sha256)
    monkeypatch.setattr(runner, "acquire", acquire)

    async def leave_for_retry():
        task = runner._preparing(spec)
        assert await task == spec.sha256
        assert runner._pending[spec.sha256] is task

    # As in a timed-out API request, the package finished but its result
    # was still waiting for the caller when that event loop was closed.
    with asyncio.Runner() as first:
        first.run(leave_for_retry())
    with asyncio.Runner() as second:
        second.run(runner.stage_packages({"tool": spec}))
    assert spec.sha256 not in runner._pending
    assert acquire.call_count == 2


async def test_cancelled_installer_does_not_cancel_another_waiter(monkeypatch):
    spec = package(b"one copy")
    ready, finish = asyncio.Event(), asyncio.Event()
    calls = []

    async def load(_, entry):
        calls.append(entry)
        ready.set()
        await finish.wait()
        return entry.sha256

    fake = Mock(wraps=asyncio)
    fake.to_thread = load
    monkeypatch.setattr(runner, "asyncio", fake)
    waiters = [
        asyncio.create_task(runner.stage_packages({"runtime": spec})) for _ in range(2)
    ]
    await asyncio.wait_for(ready.wait(), timeout=3)
    waiters[0].cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiters[0]
    assert not runner._pending[spec.sha256].cancelled()
    finish.set()
    await asyncio.wait_for(waiters[1], timeout=3)
    assert calls == [spec]
    assert spec.sha256 not in runner._pending
