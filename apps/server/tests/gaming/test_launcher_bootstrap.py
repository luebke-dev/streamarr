"""First-run and repeat launches with synthetic packages and no network."""

import hashlib
import io
import os
import subprocess
import tarfile
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from streamarr.integrations.launchers import bootstrap, install
from streamarr.integrations.launchers.catalog import BY_KEY
from streamarr.integrations.launchers.install import SetupError
from streamarr.integrations.launchers.recipes import INSTALLERS, Installer
from streamarr.integrations.runner_packages import cache as server_cache
from streamarr.integrations.runner_packages import download as fetcher


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.delenv("WINEPREFIX", raising=False)
    monkeypatch.delenv("GAME_ARGS", raising=False)
    monkeypatch.setattr(
        fetcher.urllib.request, "build_opener", Mock(side_effect=AssertionError)
    )


def fake_store(data: bytes, kind="archive") -> Installer:
    return Installer(
        "https://example.org/installer",
        hashlib.sha256(data).hexdigest(),
        kind,
        ("test-store",),
        ("cdn.example.org",),
    )


def archive(name="test-store", payload=b"not a real program"):
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w:gz") as package:
        member = tarfile.TarInfo(name)
        member.size, member.mode = len(payload), 0o755
        package.addfile(member, io.BytesIO(payload))
    return output.getvalue()


def test_catalog_is_fixed_to_validated_installers():
    assert set(BY_KEY) == set(INSTALLERS)
    for key, spec in INSTALLERS.items():
        fetcher._check_url(spec, spec.url)
        assert len(bytes.fromhex(spec.sha256)) == 32
        assert all(
            not Path(name).is_absolute() and ".." not in Path(name).parts
            for name in spec.executables
        )
        assert (spec.package in {"exe", "tool"}) == (BY_KEY[key].runner == "wine")


@pytest.mark.parametrize(
    "target",
    [
        "http://example.org/file",
        "file:///tmp/file",
        "https://example.org:8080/file",
        "https://example.org.invalid/file",
        "https://name@example.org/file",
        "https://127.0.0.1/file",
    ],
)
def test_redirect_confined_to_vendor(target):
    spec = fake_store(b"x")
    fetcher._check_url(spec, "https://cdn.example.org/file")
    with pytest.raises(SetupError):
        fetcher._VendorRedirect(spec).redirect_request(None, None, 302, "", {}, target)


def test_wrong_or_interrupted_download_cannot_be_executed_or_reused(
    tmp_path, monkeypatch
):
    data = b"wrong content"
    stream = io.BytesIO(data)
    stream.geturl = lambda: "https://cdn.example.org/file"
    stream.headers = {}
    stream.status = 200
    mock = Mock()
    mock.open.return_value = stream
    monkeypatch.setattr(fetcher.urllib.request, "build_opener", lambda *_: mock)
    spec = fake_store(b"expected data", "exe")
    cache = tmp_path / "cache"
    with (
        pytest.raises(SetupError, match="changed"),
        patch.object(subprocess, "run") as run,
    ):
        server_cache.acquire(spec, cache)
    run.assert_not_called()
    assert not (cache / spec.sha256).exists()
    assert not list(cache.glob("*.partial"))
    mock.open.reset_mock()
    mock.open.side_effect = TimeoutError
    monkeypatch.setattr(fetcher.time, "sleep", lambda _: None)
    with pytest.raises(SetupError, match="failed"):
        server_cache.acquire(spec, tmp_path / "offline")
    assert mock.open.call_count == 3
    assert not list((tmp_path / "offline").glob("*.partial"))


def test_native_installs_once_per_home_and_ignores_modified_cache(
    tmp_path, monkeypatch
):
    data = archive()
    spec = fake_store(data)
    monkeypatch.setitem(INSTALLERS, "itchio", spec)
    download = Mock(side_effect=lambda _, pending: pending.write_bytes(data))
    monkeypatch.setattr(server_cache, "download", download)
    root = tmp_path / "shared"
    for name in ("first", "second"):
        home = tmp_path / name
        home.mkdir()
        cache = root / server_cache.acquire(spec, root)
        monkeypatch.setattr(install, "PACKAGE_DIR", cache)
        (executable,) = bootstrap.prepare("linux", "itchio", home)
        assert Path(executable).is_relative_to(home)
        assert os.access(executable, os.X_OK)
        assert bootstrap.prepare("linux", "itchio", home) == [executable]
        download.assert_called_once()
        assert not (home / ".cache").exists()
        assert (cache / spec.filename).read_bytes() == data
    # Corrupted content is never executed and the server repairs only this version.
    path = cache / spec.filename
    path.chmod(0o644)
    path.write_bytes(b"partial")
    with pytest.raises(SetupError, match="invalid"):
        bootstrap.prepare("linux", "itchio", tmp_path / "third")
    server_cache.acquire(spec, root)
    assert download.call_count == 2 and path.read_bytes() == data


def test_wine_cancel_reuses_verified_package_and_preserves_saves(tmp_path, monkeypatch):
    spec = fake_store(b"test installer", "exe")
    monkeypatch.setitem(INSTALLERS, "battlenet", spec)
    prefix = tmp_path / ".wine/drive_c"
    prefix.mkdir(parents=True)
    save = prefix / "save.dat"
    save.write_bytes(b"player")
    download = Mock(
        side_effect=lambda _, pending: pending.write_bytes(b"test installer")
    )
    monkeypatch.setattr(server_cache, "download", download)
    root = tmp_path / "server"
    monkeypatch.setattr(install, "PACKAGE_DIR", root / server_cache.acquire(spec, root))
    with patch.object(subprocess, "run") as run:
        with pytest.raises(SetupError, match="incomplete"):
            bootstrap.prepare("wine", "battlenet", tmp_path)
        assert os.getenv("WINEPREFIX") == str(prefix.parent)
        cmd = run.call_args.args[0]
        assert cmd[:-1] == ["wine"]
        assert Path(cmd[-1]).is_file()

        def run_installer(command, **_):
            if command == cmd:
                (prefix / "test-store").touch()

        run.side_effect = run_installer
        expected = ["wine", str(prefix / "test-store")]
        assert bootstrap.prepare("wine", "battlenet", tmp_path) == expected
        assert Path(cmd[-1]).is_file()
        assert bootstrap.prepare("wine", "battlenet", tmp_path) == expected
        assert [c.args for c in run.call_args_list].count((cmd,)) == 2
        download.assert_called_once()
        assert save.read_bytes() == b"player"


def test_rejects_mismatched_store_and_external_prefix_before_wine(
    tmp_path, monkeypatch
):
    home = tmp_path / "player"
    home.mkdir()
    with patch.object(subprocess, "run") as run:
        for runner, key in [
            ("wine", "steam"),
            ("linux", "battlenet"),
            ("wine", "arbitrary"),
        ]:
            with pytest.raises(SetupError):
                bootstrap.prepare(runner, key, home)
        monkeypatch.setenv("WINEPREFIX", str(tmp_path / "other"))
        with pytest.raises(SetupError):
            bootstrap.prepare("wine", "", home)
        (home / ".wine").symlink_to(tmp_path)
        with pytest.raises(SetupError):
            bootstrap.prepare("wine", "battlenet", home)
        run.assert_not_called()


def test_native_archive_traversal_does_not_touch_sibling(tmp_path):
    payload = archive("../wrong")
    original = tmp_path / "wrong"
    original.write_text("unchanged")
    path = tmp_path / "file.tar.gz"
    path.write_bytes(payload)
    with pytest.raises(tarfile.OutsideDestinationError):
        install._native(fake_store(payload), path, tmp_path / "app")
    assert original.read_text() == "unchanged"


def test_direct_game_uses_argument_vector_and_prevents_parallel_setup(
    tmp_path, monkeypatch
):
    executable = tmp_path / "a game"
    executable.touch(mode=0o755)
    monkeypatch.setenv("GAME_EXE", str(executable))
    monkeypatch.setenv("GAME_ARGS", '--save "a path"')
    monkeypatch.delenv("STREAMARR_LAUNCHER", raising=False)

    def simulate_game(cmd, *, cwd):
        assert cmd == [str(executable), "--save", "a path"]
        assert cwd == tmp_path
        with pytest.raises(SetupError, match="Another game"):
            bootstrap.session("linux", tmp_path)
        return subprocess.CompletedProcess(cmd, 0)

    with patch.object(subprocess, "run", side_effect=simulate_game):
        assert bootstrap.session("linux", tmp_path) == 0
        assert bootstrap.session("linux", tmp_path) == 0


def test_wine_allows_the_bootstrapper_to_hand_off_to_an_installer(
    tmp_path, monkeypatch
):
    spec = fake_store(b"test installer", "exe")
    monkeypatch.setenv("WAYLAND_DISPLAY", "test-only")
    target = tmp_path / "test-store"
    with (
        patch.object(subprocess, "Popen") as run,
        patch.object(install.time, "sleep", side_effect=lambda _: target.touch()),
    ):
        run.return_value.poll.return_value = None
        assert install._finish_install(spec, tmp_path) == target
        run.assert_called_once_with(["wineserver", "-w"])
        run.return_value.terminate.assert_called_once()
        run.return_value.wait.assert_called_once()
