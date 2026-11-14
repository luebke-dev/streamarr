from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from streamarr.workers import downloads


@pytest.mark.asyncio
async def test_refresh_uses_internal_credentials_for_completed_jobs(monkeypatch):
    model = SimpleNamespace(api_key="test-only", guid="id")

    @asynccontextmanager
    async def session():
        yield object()

    source = SimpleNamespace(get_model_by_id=AsyncMock(return_value=model))
    client = SimpleNamespace(get_downloads=AsyncMock(return_value=[]), close=AsyncMock())
    service = SimpleNamespace(
        update_downloads_from_client=AsyncMock(return_value={"updated": 0, "completed": 1, "failed": 0}),
        get_downloader_client=lambda value: client if value.api_key else None,
    )
    monkeypatch.setattr(downloads, "sessionmanager", SimpleNamespace(session=session))
    worker = downloads.DownloadRefreshWorker(lambda db: source, lambda db: service)
    await worker.refresh_downloader("id", handle_completed_download_task=AsyncMock(), auto_download_media_item_task=AsyncMock())
    source.get_model_by_id.assert_awaited_once_with("id")
    service.update_downloads_from_client.assert_awaited_once_with(model)
    client.get_downloads.assert_awaited_once()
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
