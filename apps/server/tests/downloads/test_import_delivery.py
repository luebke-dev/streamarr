"""A long file copy must survive duplicate deliveries and the recovery timer."""

import asyncio
import uuid
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession

from streamarr.modules.downloads.models.downloads import Download, DownloadStatus
from streamarr.modules.downloads.services.download import DownloadService
from streamarr.modules.downloads.services.import_delivery import (
    MAX_DELIVERIES,
    resume_imports,
)


@pytest.mark.parametrize("with_guid", [True, False])
async def test_concurrent_delivery_returns_before_locking_the_row(with_guid):
    job = Download(guid=uuid.uuid4(), external_id="example")
    db = MagicMock(spec=AsyncSession)
    db.bind = MagicMock(spec=AsyncEngine)
    db.bind.dialect.name = "postgresql"
    guard = db.bind.begin.return_value
    connection = guard.__aenter__.return_value = MagicMock(spec=AsyncConnection)
    connection.scalar.return_value = False
    service = DownloadService(db)
    service.get_by_external_id = AsyncMock(return_value=job)
    result = await service.handle_completed_download(
        job.external_id,
        "/downloads",
        download_guid=str(job.guid) if with_guid else None,
    )
    assert result == {"success": True, "files_imported": 0, "import_in_progress": True}
    if with_guid:
        service.get_by_external_id.assert_not_awaited()
    else:
        service.get_by_external_id.assert_awaited_once_with(job.external_id)
    assert connection.scalar.await_args.args[1] == {
        "resource": f"streamarr.download_import:{job.guid}"
    }
    guard.__aexit__.assert_awaited_once()
    db.get.assert_not_awaited()


async def test_worker_cancellation_does_not_release_a_running_copy():
    db = MagicMock(spec=AsyncSession)
    db.bind = MagicMock(spec=AsyncEngine)
    db.bind.dialect.name = "postgresql"
    guard = db.bind.begin.return_value
    connection = guard.__aenter__.return_value = MagicMock(spec=AsyncConnection)
    connection.scalar.return_value = True
    job = Download(guid=uuid.uuid4(), external_id="example")
    started, finish = asyncio.Event(), asyncio.Event()

    async def place(*_args):
        started.set()
        await finish.wait()
        job.status = DownloadStatus.IMPORTED

    service = DownloadService(db)
    service.get_by_external_id = AsyncMock(return_value=job)
    service._process_completion = place
    work = asyncio.create_task(
        service.handle_completed_download(
            "example", "/downloads", download_guid=str(job.guid)
        )
    )
    await asyncio.wait_for(started.wait(), 2)
    work.cancel()
    await asyncio.sleep(0)
    guard.__aexit__.assert_not_awaited()
    finish.set()
    with pytest.raises(asyncio.CancelledError):
        await work
    assert job.status == DownloadStatus.IMPORTED
    guard.__aexit__.assert_awaited_once()


@pytest.mark.parametrize("attempt", [1, MAX_DELIVERIES])
async def test_recovery_leaves_an_active_import_alone_even_after_plugin_commit(attempt):
    receipt = {"attempt": attempt, "path": "/downloads", "files": ["movie.mkv"]}
    job = Download(
        guid=uuid.uuid4(), status=DownloadStatus.COMPLETED, import_receipt=receipt
    )
    db = MagicMock(spec=AsyncSession)
    db.get_bind.return_value.dialect.name = "postgresql"
    db.scalars.return_value = [job]
    db.scalar.return_value = False
    task = AsyncMock()
    await resume_imports(db, task)
    assert db.scalar.await_args.args[1] == {
        "resource": f"streamarr.download_import:{job.guid}"
    }
    assert job.status == DownloadStatus.COMPLETED
    assert job.import_receipt == receipt
    task.kiq.assert_not_awaited()
