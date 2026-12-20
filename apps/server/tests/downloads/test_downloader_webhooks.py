"""Terminal callbacks must respect prior imports and the downloader retry policy."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from streamarr.modules.downloads.routes import webhooks
from streamarr.modules.downloads.models.downloads import DownloadStatus


@pytest.fixture
def job(monkeypatch):
    record = SimpleNamespace(status=DownloadStatus.DOWNLOADING, user_guid=None)
    service = AsyncMock()
    service.get_by_external_id.return_value = record
    service.try_alternative_link.return_value = None
    service.retry_after_failure.return_value = None
    monkeypatch.setattr(webhooks, "DownloadService", lambda db: service)
    return service, record


async def deliver(service, **payload):
    return await webhooks._handle_downloader_webhook(
        {"id": "job", **payload}, service.db, "usenet"
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("previous", "incoming", "reason"),
    [
        (DownloadStatus.IMPORTED, "done", "already_imported"),
        (DownloadStatus.FAILED, "completed", "already_failed"),
        (DownloadStatus.COMPLETED, "failed", "already_completed"),
    ],
)
async def test_late_event_preserves_status(job, previous, incoming, reason):
    service, record = job
    record.status = previous
    assert await deliver(service, status=incoming) == {
        "ignored": True,
        "reason": reason,
    }
    assert record.status == previous
    service.db.commit.assert_not_awaited()
    service.try_alternative_link.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "payload",
    [
        {"id": {}, "status": "done"},
        {"status": "completed", "files": ["movie", {}]},
        {"status": "done", "path": ["not a path"]},
        {"status": "done", "path": {}},
        {"status": "done", "files": {}},
        {"status": "failed", "error": {"message": "failure"}},
    ],
)
async def test_invalid_payload_does_not_change_download(job, payload):
    service, record = job
    with pytest.raises(HTTPException) as exc:
        await deliver(service, **payload)
    assert exc.value.status_code == 400
    assert record.status == DownloadStatus.DOWNLOADING
    service.db.commit.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("flag", "expected"), [(False, False), (True, True), ("false", None)]
)
async def test_failure_classification_reaches_both_retry_steps(job, flag, expected):
    service, record = job
    result = await deliver(service, status="failed", error="failed job", retriable=flag)
    assert result["action"] == "failed_no_retry"
    assert record.status == DownloadStatus.FAILED
    service.try_alternative_link.assert_awaited_once_with(
        record, "failed job", expected
    )
    service.retry_after_failure.assert_awaited_once_with(record, expected)


@pytest.mark.asyncio
async def test_alternative_link_prevents_second_retry(job):
    service, _ = job
    service.try_alternative_link.return_value = SimpleNamespace(guid="alternative")
    result = await deliver(service, status="failed")
    assert result["action"] == "retry_alternative_link"
    service.retry_after_failure.assert_not_awaited()
