"""Concurrency and query budgets for repeated physical scans."""

import uuid
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import event, func, select
from sqlalchemy.exc import IntegrityError

from streamarr.modules.libraries.models.library import Library
from streamarr.modules.libraries.services.library import LibraryService
from streamarr.modules.libraries.services.library_scanner import (
    LibraryScanBusy,
    LibraryScanner,
)
from streamarr.modules.media.models.media import MediaFile, MediaItem, MediaType


@pytest.mark.asyncio
async def test_busy_library_is_rejected_before_discovery():
    db = MagicMock()
    db.get_bind.return_value.dialect.name = "postgresql"
    db.scalar = AsyncMock(return_value=False)
    service = LibraryService(db)
    service.get_library = AsyncMock()
    guid = uuid.uuid4()
    with pytest.raises(LibraryScanBusy):
        await service.scan_library_with_result(guid)
    assert db.scalar.await_args.args[1] == {
        "resource": f"streamarr.library_scan:{guid}"
    }
    service.get_library.assert_not_called()


@pytest.fixture
async def physical_library(db_session, tmp_path):
    library = Library(
        name="Movies",
        type="MOVIES",
        plugin_id="movies",
        path=str(tmp_path),
        enabled=True,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    db_session.add(library)
    await db_session.commit()
    return library


@pytest.mark.asyncio
@pytest.mark.parametrize(("size", "max_reads"), [(18, 3), (129, 4)])
async def test_repeat_scan_batches_item_lookups_and_ignores_duplicate_discovery(
    db_session, physical_library, tmp_path, size, max_reads
):
    files = []
    for index in range(size):
        path = tmp_path / f"Motion study {index}.mkv"
        path.write_bytes(b"example")
        files.append({"path": str(path), "title": path.stem})
    snapshot = [*files, files[7]]
    first = await LibraryScanner(db_session).reconcile(physical_library, snapshot)
    assert first.added == len(files)
    assert first.skipped == 1
    await db_session.commit()
    db_session.expunge_all()
    reads = []

    def count_reads(_conn, _cursor, statement, _params, _context, _many):
        if statement.lstrip().upper().startswith("SELECT"):
            reads.append(statement)

    engine = db_session.get_bind()
    event.listen(engine, "before_cursor_execute", count_reads)
    try:
        again = await LibraryScanner(db_session).reconcile(physical_library, snapshot)
    finally:
        event.remove(engine, "before_cursor_execute", count_reads)
    assert again.added == 0
    assert again.skipped == 1
    assert len(reads) <= max_reads
    assert await db_session.scalar(select(func.count(MediaFile.guid))) == len(files)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "reason", ["present", "recent", "unreadable", "reappeared", "deleted"]
)
async def test_partial_snapshot_retires_only_confirmed_missing_files(
    db_session, physical_library, tmp_path, monkeypatch, reason
):
    scanner = LibraryScanner(db_session)
    original = tmp_path / "Existing.mkv"
    original.write_bytes(b"existing")
    snapshot = [{"path": str(original), "title": original.stem}]
    start = datetime.now(UTC)
    imported = tmp_path / "New.mkv"
    imported.write_bytes(b"import")
    await scanner.reconcile(
        physical_library, [*snapshot, {"path": str(imported), "title": imported.stem}]
    )
    await db_session.commit()
    row = await db_session.scalar(select(MediaFile).filter_by(file_path=str(imported)))
    guid = row.guid
    identity = row.identity_key
    if reason in {"recent", "reappeared", "deleted"}:
        imported.unlink()
    if reason == "unreadable":
        stat = type(imported).stat

        def temporary_failure(path, **kwargs):
            if path == imported:
                raise PermissionError
            return stat(path, **kwargs)

        monkeypatch.setattr(type(imported), "stat", temporary_failure)
    if reason == "reappeared":
        refresh = scanner._refresh_file

        async def restore_during_scan(*args):
            imported.write_bytes(b"import")
            return await refresh(*args)

        monkeypatch.setattr(scanner, "_refresh_file", restore_during_scan)

    result = await scanner.reconcile(
        physical_library,
        snapshot,
        discovery_started_at=start if reason == "recent" else None,
    )
    assert result.removed == int(reason == "deleted")
    stored = await db_session.get(MediaFile, guid)
    if reason == "deleted":
        assert stored is None
    else:
        assert stored.identity_key == identity
        assert stored.file_path == str(imported)


@pytest.mark.asyncio
async def test_partial_snapshot_of_hardlink_does_not_steal_existing_claim(
    db_session, physical_library, tmp_path
):
    scanner = LibraryScanner(db_session)
    original = tmp_path / "First.mkv"
    original.write_bytes(b"movie")
    await scanner.reconcile(
        physical_library, [{"path": str(original), "title": "First"}]
    )
    await db_session.commit()
    first = await db_session.scalar(select(MediaFile))
    alias = tmp_path / "Second.mkv"
    alias.hardlink_to(original)
    result = await scanner.reconcile(
        physical_library, [{"path": str(alias), "title": "Second"}]
    )
    assert (result.added, result.removed) == (1, 0)
    assert first.file_path == str(original)
    assert await db_session.scalar(select(func.count(MediaFile.guid))) == 2


@pytest.mark.asyncio
async def test_only_duplicate_claims_are_blocked(
    db_session, physical_library, tmp_path
):
    items = [
        MediaItem(media_type=MediaType.EPISODES, title=f"Part {i}") for i in (1, 2)
    ]
    db_session.add_all(items)
    await db_session.flush()

    def file(item, library_guid):
        return MediaFile(
            media_item_guid=item.guid,
            library_guid=library_guid,
            file_path=str(tmp_path / "double.mkv"),
            file_name="double.mkv",
            file_size=20,
        )

    db_session.add_all([file(item, physical_library.guid) for item in items])
    db_session.add_all([file(items[0], None), file(items[0], None)])
    await db_session.flush()
    with pytest.raises(IntegrityError):
        async with db_session.begin_nested():
            db_session.add(file(items[0], physical_library.guid))
            await db_session.flush()
