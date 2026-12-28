"""Disc images and archives remain data until the normal administrator review."""

import os
import shutil
import stat
import subprocess
from io import BytesIO
from threading import Event
from uuid import UUID
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

import pytest

from streamarr.modules.gaming.services.installs import archives, storage, worker
from streamarr.modules.gaming.services.installs.storage import InstallError
from tests.gaming.fixtures.archive_data import rar4, rar5
from tests.gaming.fixtures.build_api import PLAN, SETUP
from tests.gaming.fixtures.build_api import installation_flow as installation_flow


def package(flow):
    source = flow.package.folder.parent / "bundle"
    source.mkdir()
    return source


def bundle(path, entries):
    with ZipFile(path, "w") as archive:
        for name, value in entries.items():
            archive.writestr(name, value)


def create_image(flow, source, kind):
    if kind in {"rar4", "rar5"}:
        (source / "game.rar").write_bytes(rar4() if kind == "rar4" else rar5())
        return "game.rar"
    if kind == "zip":
        bundle(source / "game.zip", {"game": b"\x7fELFdemo", "asset.dat": b"asset"})
        return "game.zip"
    executable = (
        shutil.which("xorriso")
        if kind == "iso"
        else shutil.which("7z") or shutil.which("7zz")
    )
    if not executable:
        pytest.skip(f"Install a {kind} creator to generate this fixture")
    # Use random companion data so the split set really has several volumes.
    (flow.package.folder / "asset.dat").write_bytes(os.urandom(320098))
    if kind == "iso":
        args = ["-as", "mkisofs", "-R", "-o", str(source / "game.iso"), "."]
        name = "game.iso"
    else:
        args = ["a", "-mx=0", "-v64k", str(source / "game.7z"), "game", "asset.dat"]
        name = "game.7z.001"
    subprocess.run(
        [executable, *args],
        cwd=flow.package.folder,
        check=True,
        capture_output=True,
        timeout=30,
    )
    return name


@pytest.mark.parametrize("kind", ["zip", "7z", "iso", "rar4", "rar5"])
async def test_disc_or_split_package_rejoins_normal_review_without_mount(flow, kind):
    source = package(flow)
    selected = create_image(flow, source, kind)
    original = {f.name: f.read_bytes() for f in source.iterdir()}
    job = await flow.begin(directory="bundle")
    attempt = UUID(job["attempt"])
    assert job["archives"] == [selected]
    assert (
        await flow.action("unpack", 409, archive=selected, confirmed=False)
        == "confirm_required"
    )
    assert (
        await flow.action("unpack", 409, archive="wrong.zip") == "unsupported_archive"
    )
    assert await flow.action("unpack", archive=selected) == "unpacking"
    assert await flow.action("unpack", 409, archive=selected) == "phase_changed"
    assert await flow.run() == "waiting"
    assert flow.details["archive"] == selected and flow.details["archives"] == []
    assert flow.details["package"]["programs"] == [{"path": "game", "kind": "linux"}]
    assert await flow.action("unpack", 409, archive=selected) == "unsupported_archive"
    expanded = storage.expanded(attempt)
    assert (expanded / "asset.dat").read_bytes() == (
        flow.package.folder / "asset.dat"
    ).read_bytes()
    assert stat.S_IMODE((expanded / "game").stat().st_mode) == 0o400
    assert await flow.action("stage", plan=PLAN) == "staging"
    assert await flow.run() == "draft"
    assert flow.details["archive"] == selected
    assert not expanded.parent.exists()
    assert flow.details["package"]["count"] == 2
    assert flow.package.start.await_count == 0
    await flow.check()
    assert {f.name: f.read_bytes() for f in source.iterdir()} == original


async def test_deflated_zip_keeps_legacy_and_unicode_paths_in_the_same_build(flow):
    source = package(flow)
    path = source / "mixed.zip"
    with ZipFile(path, "w", compression=ZIP_DEFLATED) as archive:
        archive.writestr("game", b"\x7fELFdemo")
        archive.writestr("Bucher/Anleitung.txt", b"fixture")
        archive.writestr("設定/🎮.cfg", b"unicode")
    # Keep one unflagged CP437 path even if the Python version defaults
    # to UTF-8 when writing non-ASCII names. Update both ZIP headers.
    original = path.read_bytes().replace(b"Bucher/", b"B\x81cher/")
    path.write_bytes(original)
    job = await flow.begin(directory="bundle")
    assert await flow.action("unpack", archive=path.name) == "unpacking"
    assert await flow.run() == "waiting"
    assert await flow.action("stage", plan=PLAN) == "staging"
    assert await flow.run() == "draft"
    root = storage.folder(UUID(job["attempt"]), setup=False) / "files"
    assert (root / "Bücher/Anleitung.txt").read_bytes() == b"fixture"
    assert (root / "設定/🎮.cfg").read_bytes() == b"unicode"
    assert path.read_bytes() == original
    flow.package.start.assert_not_awaited()


@pytest.mark.parametrize("build", [rar4, rar5])
@pytest.mark.parametrize("fault", ["crc", "volume", "truncated"])
async def test_invalid_rar_download_stops_before_review(
    flow, monkeypatch, build, fault
):
    source = package(flow)
    path = source / "content.rar"
    contents = build(volume=fault == "volume")
    if fault == "crc":
        contents = contents.replace(b"asset.datasset", b"asset.datASSET")
    if fault == "truncated":
        contents = contents[:-3]
    path.write_bytes(contents)
    monkeypatch.setattr(
        storage, "is_within_allowed_roots", lambda value: value == str(source)
    )
    await flow.receive(source)
    attempt = UUID(flow.details["attempt"])
    assert await flow.action("unpack", archive=path.name) == "unpacking"
    assert await worker.work_once(flow.package.db, flow.guid)
    detail = await flow.detail()
    assert (detail["phase"], detail["reason"]) == ("failed", "invalid_archive")
    assert not storage.expanded(attempt).parent.exists()
    assert flow.package.start.await_count == 0
    assert path.read_bytes() == contents


async def test_archive_components_rechecked_after_extract_and_refresh(flow):
    source = package(flow)
    data = {
        "Setup.exe": b"MZdemo",
        "part1.bin": b"part",
        "voice-selective-de.bin": b"voice",
    }
    bundle(source / "installer.zip", data)
    job = await flow.begin(directory="bundle")
    attempt = UUID(job["attempt"])
    for revision in range(2):
        await flow.action("unpack", archive="installer.zip")
        assert await flow.run() == "waiting"
        assert flow.details["package"]["components"] == ["voice-selective-de.bin"]
        if not revision:
            assert await flow.action("stage", 409, plan=SETUP) == "missing_volume"
            bundle(source / "installer.zip", {**data, "part2.bin": b"part"})
            assert await flow.action("refresh") == "waiting"
            assert not storage.expanded(attempt).parent.exists()
            assert flow.details["archives"] == ["installer.zip"]
    await flow.action("stage", plan=SETUP)
    assert await flow.run() == "prepared"
    assert flow.details["archive"] == "installer.zip"
    assert flow.details["package"]["count"] == 4


async def test_cancel_after_expansion_removes_only_the_disposable_copy(flow):
    source = package(flow)
    name = create_image(flow, source, "zip")
    job = await flow.begin(directory="bundle")
    await flow.action("unpack", archive=name)
    await flow.run()
    assert await flow.action("cancel") == "discarding"
    assert await flow.run() == "cancelled"
    assert not storage.expanded(UUID(job["attempt"])).parent.exists()
    assert (source / name).is_file()


async def test_numbered_receipt_identifies_missing_segment_before_read(flow):
    source = package(flow)
    for part in ("001", "003"):
        (source / f"game.7z.{part}").write_bytes(b"pack")
    await flow.begin(directory="bundle")
    assert await flow.action("unpack", 409, archive="game.7z.001") == "missing_volume"
    assert (
        await flow.action("unpack", 409, archive="game.7z.003") == "unsupported_archive"
    )


def invalid_file(path, case):
    contents = {"game": b"\x7fELFunique", "asset.dat": b"fixture-data"}
    if case == "alias":
        contents["Asset.dat"] = b"ambiguous"
    elif case == "link":
        link = ZipInfo("alias")
        link.create_system = 3
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        contents[link] = b"game"
    elif case == "unsafe":
        contents["../outside"] = b"never"
    elif case == "no_exe":
        del contents["game"]
    elif case == "ratio":
        with ZipFile(path, "w", compression=ZIP_DEFLATED) as archive:
            archive.writestr("game", b"\x7fELF" + bytes(2**20))
        return
    bundle(path, contents)
    if case == "crc":
        path.write_bytes(path.read_bytes().replace(b"fixture-data", b"changed-data"))


@pytest.mark.parametrize(
    ("case", "reason"),
    [
        ("alias", "ambiguous_package"),
        ("link", "invalid_archive"),
        ("unsafe", "unsafe_name"),
        ("crc", "invalid_archive"),
        ("ratio", "package_too_large"),
        ("no_exe", "invalid_executable"),
        ("changed", "changed_package"),
        ("missing", "missing_volume"),
        ("space", "space"),
        ("timeout", "work_interrupted"),
    ],
)
async def test_bad_archive_never_opens_a_session_or_mutates_a_source(
    flow, case, reason, monkeypatch
):
    source = package(flow)
    path = source / "content.zip"
    invalid_file(path, case)
    job = await flow.begin(directory="bundle")
    await flow.action("unpack", archive=path.name)
    if case == "changed":
        path.write_bytes(b"new")
    if case == "missing":
        path.unlink()
    if case == "space":
        monkeypatch.setattr(storage, "free_bytes", lambda: 0)
    if case == "timeout":
        monkeypatch.setattr(archives, "_READ_TIMEOUT", 0)
    before = path.read_bytes() if path.exists() else None
    assert await worker.work_once(flow.package.db, flow.guid)
    detail = await flow.detail()
    assert (detail["phase"], detail["reason"]) == ("failed", reason)
    assert not storage.expanded(UUID(job["attempt"])).parent.exists()
    assert flow.package.start.await_count == 0
    assert (path.read_bytes() if path.exists() else None) == before


def test_directory_ownership_missing_or_wrong_is_not_a_cleanup_grant(
    tmp_path, monkeypatch
):
    from uuid import uuid4

    monkeypatch.setattr(storage, "ROOT", tmp_path)
    attempt = uuid4()
    previous = storage.expanded(attempt).parent
    previous.mkdir(parents=True)
    (previous / "owner").write_text("different")
    with pytest.raises(FileExistsError):
        storage.create_expanded(attempt)
    with pytest.raises(InstallError, match="unsafe_storage"):
        storage.remove_expanded(attempt)
    assert (previous / "owner").read_text() == "different"


@pytest.mark.parametrize(
    "record",
    [
        b"not-json\n",
        b'["x",-1,false]\n',
        b'["x",0,1]\n',
        b'["x",1,true]\n',
        b'["x",0,false]',
        b'["x",5,false]\nab',
        b'["NUL.txt",0,false]\n',
        b'["./file",0,false]\n',
        b'["X",0,true]\n["x/a",0,false]\n',
        b'["x",0,false]\n["x/a",0,false]\n',
    ],
)
def test_parent_checks_reader_output_independently(tmp_path, record):
    with pytest.raises(InstallError):
        archives._receive(BytesIO(record), tmp_path, 2000, Event())


def test_stop_signal_applies_before_and_inside_each_entry(tmp_path):
    stop = Event()
    stop.set()
    with pytest.raises(InstallError, match="work_interrupted"):
        archives._receive(BytesIO(b""), tmp_path, 200, stop)
    with pytest.raises(InstallError, match="work_interrupted"):
        archives._save(BytesIO(b"x"), tmp_path / "test", 1, stop)
