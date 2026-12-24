from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from streamarr.modules.downloads.jobs import downloads


@pytest.mark.asyncio
async def test_refresh_uses_registered_service_and_closes_client(monkeypatch):
    model = SimpleNamespace(type="usenet_downloader", guid="id")

    @asynccontextmanager
    async def session():
        yield object()

    source = SimpleNamespace(get_model_by_id=AsyncMock(return_value=model))
    client = SimpleNamespace(get_downloads=AsyncMock(return_value=[]), close=AsyncMock())
    service = SimpleNamespace(
        update_downloads_from_client=AsyncMock(return_value=SimpleNamespace(updated=0, completed=[], failed=[])),
        get_downloader_client=lambda value: client if value is model else None,
    )
    monkeypatch.setattr(downloads, "sessionmanager", SimpleNamespace(session=session))
    worker = downloads.DownloadRefreshWorker(lambda db: source, lambda db: service)
    await worker.refresh_downloader("id", handle_completed_download_task=AsyncMock(), auto_download_media_item_task=AsyncMock())
    source.get_model_by_id.assert_awaited_once_with("id")
    service.update_downloads_from_client.assert_awaited_once_with(model, client)
    client.get_downloads.assert_not_awaited()
    client.close.assert_awaited_once()


@pytest.mark.asyncio
async def test_removed_downloader_is_ignored(monkeypatch):
    @asynccontextmanager
    async def session():
        yield object()

    source = SimpleNamespace(get_model_by_id=AsyncMock(return_value=None))
    service = SimpleNamespace(update_downloads_from_client=AsyncMock())
    monkeypatch.setattr(downloads, "sessionmanager", SimpleNamespace(session=session))
    worker = downloads.DownloadRefreshWorker(lambda db: source, lambda db: service)
    await worker.refresh_downloader("removed", handle_completed_download_task=AsyncMock(), auto_download_media_item_task=AsyncMock())
    service.update_downloads_from_client.assert_not_awaited()


@pytest.mark.asyncio
async def test_unreachable_downloader_closes_client(monkeypatch):
    import httpx

    @asynccontextmanager
    async def session():
        yield object()

    model = SimpleNamespace(label="Offline")
    client = SimpleNamespace(close=AsyncMock())
    source = SimpleNamespace(get_model_by_id=AsyncMock(return_value=model))
    service = SimpleNamespace(
        update_downloads_from_client=AsyncMock(side_effect=httpx.ConnectError("unreachable")),
        get_downloader_client=lambda value: client,
    )
    monkeypatch.setattr(downloads, "sessionmanager", SimpleNamespace(session=session))
    worker = downloads.DownloadRefreshWorker(lambda db: source, lambda db: service)
    await worker.refresh_downloader("id", handle_completed_download_task=AsyncMock(), auto_download_media_item_task=AsyncMock())
    client.close.assert_awaited_once()


@pytest.mark.asyncio
async def test_usenet_only_syncs_live_progress():
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, MagicMock
    from uuid import uuid4

    from streamarr.modules.downloads.services.download import DownloadService

    db = AsyncMock()
    result = MagicMock()
    db.execute.return_value = result
    row = SimpleNamespace(external_id="job", status="Queued", progress=0, speed_bps=0)
    result.scalars.return_value.all.return_value = [row]
    client = AsyncMock()
    downloader = SimpleNamespace(guid=uuid4(), type="usenet_downloader")
    for state in ("Downloading", "Paused", "Completed", "Failed"):
        client.get_downloads.return_value = [
            {"external_id": "job", "status": state, "progress": 25, "speed_bps": 0}
        ]
        report = await DownloadService(db).update_downloads_from_client(downloader, client)
        assert not report.completed and not report.failed
        assert row.status == ("Downloading" if state == "Downloading" else "Paused")
    assert row.progress == 25
    assert db.execute.await_count == 2
