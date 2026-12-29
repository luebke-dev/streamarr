"""No network, proprietary archives or account data required."""

import os
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from streamarr.integrations.launchers import casc, private_data
from streamarr.integrations.launchers.install import SetupError
from streamarr.modules.gaming.services.installs import casc_store as store
from streamarr.modules.gaming.services.installs.storage import InstallError


@pytest.fixture
def root(tmp_path, monkeypatch):
    folder = tmp_path / "store"
    for name in ("live/Data/data", "update", "versions"):
        (folder / name).mkdir(parents=True)
    data = folder / "live/Data"
    (data / "data/data.000").write_bytes(b"fixture")
    (data / "data/01020304ab.idx").write_bytes(b"index")
    for edition in ("wowf", "wow_classic"):
        (data / edition).mkdir()
        (data / edition / ".residency").write_bytes(b"ready")
    monkeypatch.setattr(casc, "RESERVE", 0)
    monkeypatch.setattr(store, "_RUNNER", os.getuid())
    yield folder
    # The published tree is sealed. The test owns its disposable files.
    for d in [folder, *folder.rglob("*")]:
        if not d.is_symlink() and d.is_dir():
            d.chmod(0o700)


def _prepare(root):
    with store._locked(root):
        store.prepare(root, 0, allow_copy=True)
    data = root / "update/Data"
    (data / "data/data.000").write_bytes(b"content after update")
    return data


def _review(root):
    return store._review(root / "live/Data", root / "update/Data")["review"]


def test_private_patch_and_rollback_survive_process_exit_and_readers(root):
    old = root / "live/Data"
    stage = _prepare(root)
    assert not (old / "data/data.000").samefile(stage / "data/data.000")
    review = _review(root)
    assert (old / "data/data.000").read_bytes() == b"fixture"
    with pytest.raises(InstallError, match="test_required"):
        store.publish(root, review, tested=False)
    with (
        store._locked(root),
        patch.object(store, "_exchange", side_effect=InterruptedError),
        pytest.raises(InterruptedError),
    ):
        store.publish(root, review, tested=True)
    assert (old / "data/data.000").read_bytes() == b"fixture"
    assert not stage.exists()
    with store._locked(root):
        store.publish(root, review, tested=True)
    assert (old / "data/data.000").read_bytes() == b"content after update"
    assert (old / "wow_classic/.residency").read_bytes() == b"ready"
    assert not (old.stat().st_mode & 0o022)
    assert not ((old / "data/data.000").stat().st_mode & 0o222)
    with pytest.raises(InstallError, match="changed_package"):
        store.publish(root, review, tested=True)
    with store._locked(root):
        store.rollback(root, review)
    assert (old / "data/data.000").read_bytes() == b"fixture"
    with pytest.raises(InstallError, match="changed_package"):
        store.rollback(root, review)


def test_two_players_can_read_and_parked_reader_still_excludes_maintenance(
    root, monkeypatch
):
    live = root / "live"
    monkeypatch.setattr(casc, "LIVE", live)
    monkeypatch.setattr(casc, "GAME", live)
    real = os.statvfs

    def mounts(p):
        return SimpleNamespace(f_flag=os.ST_RDONLY) if p == live else real(p)

    monkeypatch.setattr(os, "statvfs", mounts)
    with casc.session("wine", "battlenet", root / "alice"):
        with casc.session("wine", "battlenet", root / "bob"):
            with pytest.raises(SetupError, match="parked"), store._locked(root):
                pass
        with pytest.raises(SetupError, match="parked"), store._locked(root):
            pass
    with store._locked(root):
        with (
            pytest.raises(SetupError, match="in use"),
            casc.session("wine", "battlenet", root / "bob"),
        ):
            pass


def test_maintenance_profile_requires_a_stage_and_excludes_other_variants(
    root, monkeypatch
):
    live = root / "live"
    monkeypatch.setattr(casc, "LIVE", live)
    monkeypatch.setattr(casc, "GAME", root / "update")
    real = os.statvfs
    monkeypatch.setattr(
        os,
        "statvfs",
        lambda p: SimpleNamespace(f_flag=os.ST_RDONLY) if p == live else real(p),
    )
    with (
        pytest.raises(SetupError, match="prepare"),
        casc.session("wine", "battlenet", root / "admin"),
    ):
        pass
    _prepare(root)
    with casc.session("wine", "battlenet", root / "admin"):
        with (
            pytest.raises(SetupError, match="in use"),
            casc.session("wine", "battlenet", root / "someone"),
        ):
            pass
        with pytest.raises(SetupError, match="in use"), store._locked(root):
            pass


def test_new_process_cannot_acquire_a_second_update_lease(root):
    code = """
import fcntl, os, sys
fd = os.open(sys.argv[1], os.O_DIRECTORY)
try:
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
except BlockingIOError:
    sys.exit(7)
"""
    command = [sys.executable, "-I", "-S", "-c", code, str(root / "live")]
    with store._locked(root):
        assert subprocess.run(command, check=False).returncode == 7
    assert subprocess.run(command, check=False).returncode == 0


@pytest.mark.parametrize("reflink", [False, True])
def test_spare_space_includes_download_and_rewrites_before_copy(
    root, reflink, monkeypatch
):
    monkeypatch.setattr(store, "_probe", lambda _: reflink)
    with patch.object(store, "_give_to_runner", side_effect=AssertionError):
        with pytest.raises(SetupError, match="space"):
            store.prepare(root, 2**55, allow_copy=True)
    assert list((root / "update").iterdir()) == []


def test_full_copy_requires_consent_and_no_silent_fallback_after_probe(
    root, monkeypatch
):
    monkeypatch.setattr(store, "_probe", lambda _: False)
    with pytest.raises(InstallError, match="confirmation"):
        store.prepare(root, 0, allow_copy=False)
    monkeypatch.setattr(store, "_probe", lambda _: True)
    monkeypatch.setattr(private_data, "try_reflink", lambda *_: False)
    with pytest.raises(InstallError, match="clone_failed"):
        store.prepare(root, 0, allow_copy=True)
    assert not (root / "update/Data").exists()
    assert not list(root.glob(".prepare-*"))


def test_no_publication_after_mutation_or_unrelated_credentials(root):
    stage = _prepare(root)
    approval = _review(root)
    path = stage / "data/data.000"
    before = path.stat()
    path.write_bytes(b"z" * before.st_size)
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    with pytest.raises(InstallError, match="changed_package"):
        store.publish(root, approval, tested=True)
    (stage / ".product.db").write_bytes(b"private")
    with pytest.raises(InstallError, match="unexpected_casc"):
        _review(root)
    assert (root / "live/Data/data/data.000").read_bytes() == b"fixture"


@pytest.mark.parametrize("link", ["symlink", "hardlink", "fifo"])
def test_refuse_special_files_even_with_valid_data_names(root, link):
    stage = _prepare(root)
    special = stage / "data/data.001"
    outside = root.parent / "private"
    outside.write_bytes(b"original")
    if link == "symlink":
        special.symlink_to(outside)
    elif link == "hardlink":
        special.hardlink_to(outside)
    else:
        os.mkfifo(special)
    with pytest.raises(InstallError):
        _review(root)
    assert outside.read_bytes() == b"original"


def test_invalid_root_and_second_staging_request_fail_closed(root, tmp_path):
    alias = tmp_path / "alias"
    alias.symlink_to(root)
    with pytest.raises(InstallError, match="unsafe"), store._locked(alias):
        pass
    _prepare(root)
    with pytest.raises(InstallError, match="already_prepared"):
        store.prepare(root, 0, allow_copy=True)
    with pytest.raises(InstallError, match="invalid_review"):
        store.rollback(root, "../other")


@pytest.mark.parametrize("edition", ["wowf", "wow_classic"])
def test_update_cannot_silently_remove_an_edition(root, edition):
    stage = _prepare(root)
    (stage / edition / ".residency").unlink()
    (stage / edition).rmdir()
    with pytest.raises(InstallError, match="changed_casc_products"):
        _review(root)
    assert (root / "live/Data" / edition / ".residency").exists()


@pytest.mark.parametrize("path", ["data/data.001", "data/01020304aa.idx"])
def test_another_valid_file_cannot_hide_a_truncated_download(root, path):
    stage = _prepare(root)
    (stage / path).touch()
    with pytest.raises(InstallError, match="incomplete_casc"):
        _review(root)


@pytest.mark.parametrize("path", ["account", "config/aa/bb/account"])
def test_empty_personal_folders_do_not_leak_into_a_build(root, path):
    stage = _prepare(root)
    (stage / path).mkdir(parents=True)
    with pytest.raises(InstallError, match="unexpected_casc_directory"):
        _review(root)


@pytest.mark.parametrize("name", ["live/Data", "update/Data", "versions"])
def test_managed_paths_must_be_real_directories(root, name):
    path = root / name
    target = root / "moved"
    if path.exists():
        path.rename(target)
    else:
        target.mkdir()
    path.symlink_to(target, target_is_directory=True)
    with pytest.raises(InstallError, match="unsafe_storage"), store._locked(root):
        pass


def test_repeated_review_cannot_replace_the_new_stage_with_an_old_copy(root):
    _prepare(root)
    review = _review(root)
    with store._locked(root):
        store.publish(root, review, tested=True)
    with store._locked(root):
        store.rollback(root, review)
    stage = _prepare(root)
    with (
        store._locked(root),
        pytest.raises(InstallError, match="version_slot_occupied"),
    ):
        store.publish(root, review, tested=True)
    assert (root / "live/Data/data/data.000").read_bytes() == b"fixture"
    assert stage.is_dir()


def test_failed_patch_can_be_set_aside_without_deleting_it_or_publishing_it(root):
    stage = _prepare(root)
    (stage / "data/data.000").write_bytes(b"")
    with pytest.raises(InstallError, match="incomplete_casc"):
        _review(root)
    with store._locked(root):
        kept = store.set_aside(root)
    rejected = root / "versions" / kept["retained"]
    assert rejected.stat().st_mode & 0o777 == 0o700
    assert (rejected / "Data/data/data.000").read_bytes() == b""
    assert (root / "live/Data/data/data.000").read_bytes() == b"fixture"
    with pytest.raises(InstallError, match="stage_required"):
        store.set_aside(root)
    with store._locked(root):
        store.prepare(root, 0, allow_copy=True)
    assert (stage / "data/data.000").read_bytes() == b"fixture"
