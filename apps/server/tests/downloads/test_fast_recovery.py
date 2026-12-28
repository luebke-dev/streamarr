"""A Play timeout may be retried only after proof that its ID wasn't accepted."""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import httpx
import pytest
from sqlalchemy import func, select

from streamarr.modules.downloads.models.downloads import Download
from streamarr.modules.downloads.services.download import DownloadService
from streamarr.modules.storage.services import storage_cleanup
from tests.downloads.album_jobs import offers, pending

pytestmark = pytest.mark.asyncio


def refusal(status):
    request = httpx.Request("GET", "https://example.test/api/jobs/example")
    return httpx.HTTPStatusError(
        "query failed",
        request=request,
        response=httpx.Response(status, request=request),
    )


async def timed_out(db, monkeypatch):
    target, _, _, links = await offers(db)
    job = pending(target, links[0], 10)
    job.dispatch_started_at = job.updated_at = datetime.now(UTC).replace(
        tzinfo=None
    ) - timedelta(seconds=45)
    job.external_id = str(job.guid)
    job.error_reason = "ReadTimeout"
    db.add(job)
    await db.commit()
    service = DownloadService(db)
    client = AsyncMock()
    client.get_control.return_value = {"paused": False}
    client.get_job.side_effect = refusal(404)
    client.add_by_url.return_value = {"job_id": str(job.guid)}
    monkeypatch.setattr(
        service,
        "get_downloader_client",
        lambda d: client if d.guid == target.guid else None,
    )
    monkeypatch.setattr(
        storage_cleanup, "download_blockers", AsyncMock(return_value=[])
    )
    return service, client, job, target, links[0]


async def test_missed_acknowledgement_reuses_original_token_and_link(
    db_session, monkeypatch
):
    service, client, job, target, link = await timed_out(db_session, monkeypatch)
    await service.recover_playback(target, client)
    await service.recover_playback(target, client)
    client.get_job.assert_awaited_once_with(str(job.guid))
    client.add_by_url.assert_awaited_once_with(
        link.link, job_id=str(job.guid), priority=10
    )
    assert job.status == "queued" and job.error_reason is None
    assert await db_session.scalar(select(func.count()).select_from(Download)) == 1


async def test_same_transport_failure_does_not_repeat_on_each_poll(
    db_session, monkeypatch
):
    service, client, job, target, _ = await timed_out(db_session, monkeypatch)
    client.add_by_url.side_effect = httpx.ReadTimeout("timeout")
    await service.recover_playback(target, client)
    await service.recover_playback(target, client)
    client.add_by_url.assert_awaited_once()
    assert job.status == "pending" and job.external_id == str(job.guid)


@pytest.mark.parametrize(
    "reason",
    [
        "storage",
        "service_paused",
        "paused",
        "normal",
        "prefetch",
        "recent",
        "old",
        "no_token",
        "client_known",
        "terminal",
        "client_error",
        "no_link",
    ],
)
async def test_no_unsafe_retries(reason, db_session, monkeypatch):
    service, client, job, target, _ = await timed_out(db_session, monkeypatch)
    if reason == "storage":
        storage_cleanup.download_blockers.return_value = [{"level": "critical"}]
    elif reason == "service_paused":
        client.get_control.return_value = {"paused": True}
    elif reason == "paused":
        job.status = "Paused"
    elif reason == "normal":
        job.priority = 5
    elif reason == "prefetch":
        job.priority = 9
    elif reason == "recent":
        job.updated_at = datetime.now(UTC).replace(tzinfo=None)
    elif reason == "old":
        job.created_at = datetime.now(UTC).replace(tzinfo=None) - timedelta(minutes=90)
    elif reason == "no_token":
        job.external_id = "unconfirmed"
    elif reason == "client_known":
        client.get_job.side_effect = None
        client.get_job.return_value = {"status": "completed"}
    elif reason == "terminal":
        job.status = "Imported"
    elif reason == "client_error":
        client.get_job.side_effect = refusal(502)
    elif reason == "no_link":
        job.media_release_link_guid = None
    if reason != "recent":
        job.updated_at = datetime.now(UTC).replace(tzinfo=None) - timedelta(seconds=55)
    await db_session.commit()
    if reason == "client_error":
        with pytest.raises(httpx.HTTPStatusError):
            await service.recover_playback(target, client)
    else:
        await service.recover_playback(target, client)
    client.add_by_url.assert_not_awaited()
