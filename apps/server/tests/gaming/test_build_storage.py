"""Only files from a particular receipt can be read by a managed runner."""

from __future__ import annotations

import json
import os
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import select

from streamarr.modules.gaming.models.installations import BuildReceipt, GameBuild
from streamarr.modules.gaming.services.installs import queue, storage
from streamarr.modules.media.models.media import MediaItem, MediaType


@pytest.fixture
def inbox(tmp_path, monkeypatch):
    folder = tmp_path / "downloads"
    folder.mkdir()
    storage_root = tmp_path / "library"
    storage_root.mkdir(mode=0o700)
    monkeypatch.setattr(storage, "ROOT", storage_root)
    monkeypatch.setenv(
        "DOWNLOADER_MOUNT_MAP", json.dumps({"test": ["/downloads", str(folder)]})
    )
    monkeypatch.setattr(storage, "RESERVE", 0)
    return folder


def _package(inbox, *, installer=False):
    (inbox / "Game").mkdir()
    (inbox / "Game/Play").write_bytes(b"\x7fELFprogram")
    (inbox / "Setup.exe").write_bytes(b"MZsetup")
    (inbox / "Other").write_bytes(b"not in package")
    (inbox / "data-01.bin").write_bytes(b"game")
    names = ["Game/Play", "Setup.exe", "data-01.bin", "selective-French.bin"]
    path, manifest = storage.inspect_package(inbox, names)
    return SimpleNamespace(
        source_path=path,
        manifest=manifest,
        attempt=uuid4(),
        components=[],
        plan={
            "method": "installer" if installer else "portable",
            "working_bytes": 1024,
            "required": [],
        },
    )


def test_staging_excludes_unrelated_titles_and_undeclared_siblings(inbox):
    job = _package(inbox)
    bundle = storage.stage(job, library=inbox)
    target = storage.folder(job.attempt, setup=False)
    assert (target / "ready").read_text() == bundle["stamp"]
    assert os.access(target / "files/Game/Play", os.X_OK)
    assert not (target / "files/Other").exists()
    assert storage.executable(bundle["files"], "Game/Play", "linux")["sha256"]
    with pytest.raises(storage.InstallError, match="invalid_executable"):
        storage.executable(bundle["files"], "Game/Play", "wine")
    with pytest.raises(FileExistsError):
        storage.stage(job, library=inbox)
    storage.remove_tree(job.attempt, setup=False)
    assert not target.exists()
    assert (inbox / "Game/Play").read_bytes() == b"\x7fELFprogram"


def test_repack_gaps_required_and_unselected_languages(inbox):
    job = _package(inbox, installer=True)
    job.components = ["selective-French.bin"]
    with pytest.raises(storage.InstallError, match="missing_volume"):
        storage.stage(job, library=inbox)
    job.components = []
    job.plan["required"] = ["data-02.bin"]
    with pytest.raises(storage.InstallError, match="missing_volume"):
        storage.stage(job, library=inbox)
    (inbox / "data-03.bin").write_bytes(b"missing second")
    _, incomplete = storage.inspect_package(inbox, ["data-01.bin", "data-03.bin"])
    with pytest.raises(storage.InstallError, match="missing_volume"):
        storage.checked_files(incomplete, [], [])
    job.plan["required"] = []
    storage.stage(job, library=inbox)
    target = storage.folder(job.attempt, setup=True)
    with pytest.raises(storage.InstallError, match="empty_package"):
        storage.freeze(job)
    (target / "files/Play.exe").write_bytes(b"MZoutput")
    version = storage.freeze(job)
    assert version["bytes"] == len(b"MZoutput")
    assert [r["path"] for r in version["files"]] == ["Play.exe"]
    assert not (target / "files").exists()
    assert (target / "input/Setup.exe").is_file()


def test_refuse_unsafe_conflicting_or_replaced_paths(inbox):
    job = _package(inbox)
    with pytest.raises(storage.InstallError, match="unscoped_package"):
        storage.inspect_package(inbox, [])
    for value in [
        "/tmp/setup",
        "../test",
        "nested/../test",
        "bin//x",
        "foo\\file",
        "C:setup.exe",
    ]:
        with pytest.raises(storage.InstallError, match="unsafe_name"):
            storage.inspect_package(inbox, [value])
    (inbox / "unsafe").symlink_to(inbox / "Other")
    with pytest.raises(storage.InstallError, match="unsafe_package"):
        storage.inspect_package(inbox, ["unsafe"])
    (inbox / "shadow").hardlink_to(inbox / "Other")
    with pytest.raises(storage.InstallError, match="unsafe_package"):
        storage.inspect_package(inbox, ["shadow"])
    os.mkfifo(inbox / "pipe")
    with pytest.raises(storage.InstallError, match="unsafe_package"):
        storage.inspect_package(inbox, ["pipe"])
    with pytest.raises(storage.InstallError, match="ambiguous"):
        storage.inspect_package(inbox, ["Game/Play", "game/play"])
    (inbox / "Game/Play").write_bytes(b"replacement")
    with pytest.raises(storage.InstallError, match="changed_package"):
        storage.stage(job, library=inbox)
    assert not (storage.folder(job.attempt, setup=False) / "ready").exists()


def test_low_space_and_verification_failure_never_replace_a_version(inbox, monkeypatch):
    job = _package(inbox)
    good = storage.stage(job, library=inbox)
    previous = storage.folder(job.attempt, setup=False)
    job.attempt = uuid4()
    with monkeypatch.context() as patch:
        patch.setattr(storage, "free_bytes", lambda: 1)
        with pytest.raises(storage.InstallError, match="space"):
            storage.stage(job, library=inbox)
    job.plan["trusted_stamp"] = "e" * 64
    with pytest.raises(storage.InstallError, match="changed_package"):
        storage.stage(job, library=inbox)
    assert (previous / "ready").read_text() == good["stamp"]


@pytest.mark.asyncio
async def test_two_requests_and_a_duplicate_share_one_exact_build(
    inbox, db_session, test_user, test_user2
):
    row = MediaItem(title="Fixture", media_type=MediaType.GAMES)
    db_session.add(row)
    await db_session.commit()
    job = _package(inbox)
    context = {
        "title": "Game",
        "source": "download",
        "product": "game",
        "edition": "v",
        "release": "1",
        "path": job.source_path,
        "manifest": job.manifest,
    }
    a = SimpleNamespace(guid=uuid4(), user_guid=test_user.guid)
    b = SimpleNamespace(guid=uuid4(), user_guid=test_user2.guid)
    for player, expected in [(a, True), (a, False), (b, False)]:
        entry, created = await queue.enqueue(
            db_session, row.guid, **context, download=player
        )
        assert created is expected
        await db_session.commit()
    assert (await db_session.scalars(select(GameBuild))).one().guid == entry.guid
    assert {r.requester for r in await db_session.scalars(select(BuildReceipt))} == {
        test_user.guid,
        test_user2.guid,
    }
    for key, value in [
        ("product", "Game"),
        ("source", "gog"),
        ("edition", "v2"),
        ("release", "2"),
        ("components", ["foo"]),
    ]:
        other, created = await queue.enqueue(
            db_session, row.guid, **{**context, key: value}
        )
        assert created and other.attempt != entry.attempt


def test_running_output_is_sampled_without_opening_changing_files(inbox, monkeypatch):
    job = _package(inbox, installer=True)
    storage.stage(job, library=inbox)
    output = storage.folder(job.attempt, setup=True) / "files"
    for index in range(520):
        (output / str(index)).touch()
    changing = output / "current"
    with changing.open("wb") as file:
        # No file is immutable yet. There must be no open()+fstat() race here.
        monkeypatch.setattr(
            storage, "_source", lambda *_: pytest.fail("opened a live output file")
        )
        file.write(b"A")
        file.flush()
        sample = storage.progress(job.attempt)
        assert not sample["partial"] and sample["bytes"] == 1 and sample["files"] == 521
        file.write(b"B")
        file.flush()
        assert storage.progress(job.attempt)["bytes"] == 2
    (output / "second").hardlink_to(changing)
    with pytest.raises(storage.InstallError, match="unsafe_package"):
        storage.progress(job.attempt)
