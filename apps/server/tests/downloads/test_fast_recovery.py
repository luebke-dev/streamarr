"""A Play timeout may be retried only after proof that its ID wasn't accepted."""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import httpx
import pytest
from sqlalchemy import func, select

from streamarr.infrastructure.storage import capacity
from streamarr.modules.downloads.models.downloads import Download
from streamarr.modules.downloads.services.download import DownloadService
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
    monkeypatch.setattr(capacity, "download_blockers", AsyncMock(return_value=[]))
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
        capacity.download_blockers.return_value = [{"level": "critical"}]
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


async def test_prefetch_retries_confirmed_missing_job_without_promoting_it(
    db_session, monkeypatch
):
    service, client, job, target, link = await timed_out(db_session, monkeypatch)
    job.updated_at = datetime.now(UTC).replace(tzinfo=None) - timedelta(seconds=90)
    job.priority = 9
    await db_session.commit()
    await service.recover_playback(target, client)
    await service.recover_playback(target, client)
    client.get_job.assert_awaited_once_with(str(job.guid))
    client.add_by_url.assert_awaited_once_with(
        link.link, job_id=str(job.guid), priority=9
    )
    assert job.status == "queued" and job.error_reason is None


async def test_prefetch_never_recovers_a_blocked_link(db_session, monkeypatch):
    service, client, job, target, link = await timed_out(db_session, monkeypatch)
    job.updated_at = datetime.now(UTC).replace(tzinfo=None) - timedelta(seconds=90)
    job.priority = 9
    link.blacklisted_reason = "no longer selectable"
    await db_session.commit()
    await service.recover_playback(target, client)
    client.add_by_url.assert_not_called()


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        ({"descriptor_error": "upstream", "source_status": 429}, "Indexer HTTP 429"),
        ({"descriptor_error": "upstream", "source_status": 503}, "Indexer HTTP 503"),
        ({"descriptor_error": "vpn_offline"}, "VPN offline"),
        ({"descriptor_error": "timeout"}, "Indexer timeout"),
        (
            {"descriptor_error": "upstream", "source_status": "secret"},
            "Downloader HTTP 503",
        ),
        ({"descriptor_error": ["untrusted"]}, "Downloader HTTP 503"),
        ({"error": "secret"}, "Downloader HTTP 503"),
    ],
)
async def test_submission_hides_credentials_and_distinguishes_indexer_from_downloader(
    db_session, monkeypatch, caplog, payload, expected
):
    from streamarr.modules.downloads.services.download_control import (
        playback_download_state,
    )

    service, client, job, target, link = await timed_out(db_session, monkeypatch)
    failure = refusal(503)
    failure.response = httpx.Response(
        503,
        json={"error": "https://example.test?api_key=secret", **payload},
        request=failure.request,
    )
    client.add_by_url.side_effect = failure
    await service.recover_playback(target, client)
    assert job.error_reason == expected
    assert "secret" not in caplog.text
    assert job.status == "pending"
    job.downloader = target
    monkeypatch.setattr(
        "streamarr.modules.downloads.services.download_control.DownloaderService.get_client",
        lambda d: client,
    )
    assert (await playback_download_state(job))[
        "download_phase"
    ] == "retrying_submission"


async def test_poll_clears_a_previous_unacknowledged_submission(
    db_session, monkeypatch
):
    service, client, job, target, _ = await timed_out(db_session, monkeypatch)
    client.get_downloads.return_value = [
        {"external_id": str(job.guid), "status": "queued"}
    ]
    await service.update_downloads_from_client(target, client)
    assert job.error_reason is None
    assert job.status.lower() == "queued"


@pytest.mark.parametrize(
    "reason", ["Indexer HTTP 429", "Indexer HTTP 403", "Downloader HTTP 429"]
)
async def test_quick_retry_respects_a_denied_or_throttled_source(
    db_session, monkeypatch, reason
):
    service, client, job, target, _ = await timed_out(db_session, monkeypatch)
    job.error_reason = reason
    job.updated_at = datetime.now(UTC).replace(tzinfo=None) - timedelta(minutes=2)
    await db_session.commit()
    await service.recover_playback(target, client)
    client.add_by_url.assert_not_called()


async def test_stuck_sweep_does_not_repeat_a_denied_grab(db_session, monkeypatch):
    from contextlib import asynccontextmanager

    from streamarr.modules.downloads import tasks

    _, _, job, _, _ = await timed_out(db_session, monkeypatch)
    job.error_reason = "Indexer HTTP 403"
    job.created_at = datetime.now(UTC) - timedelta(minutes=45)
    await db_session.commit()

    @asynccontextmanager
    async def session():
        yield db_session

    monkeypatch.setattr(tasks.sessionmanager, "session", session)
    assert (await tasks.retry_stuck_downloads())["stuck"] == 0
    assert job.status == "pending"


@pytest.mark.parametrize(
    "case",
    [
        "already_known",
        "global_pause",
        "manual_pause",
        "storage",
        "timeout",
        "different_id",
        "no_denial",
        "blacklisted",
        "still_denied",
    ],
)
async def test_explicit_retry_never_forces_a_new_transfer(
    db_session, monkeypatch, case
):
    service, peer, job, target, link = await timed_out(db_session, monkeypatch)
    job.error_reason = "Indexer HTTP 403"
    if case == "already_known":
        peer.get_job.side_effect = None
        peer.get_job.return_value = {"id": str(job.guid), "status": "queued"}
    elif case == "global_pause":
        peer.get_control.return_value = {"paused": True}
    elif case == "manual_pause":
        job.status = "Paused"
    elif case == "storage":
        monkeypatch.setattr(
            capacity, "download_blockers", AsyncMock(return_value=["blocked"])
        )
    elif case == "timeout":
        peer.get_job.side_effect = httpx.ReadTimeout("timeout")
    elif case == "different_id":
        job.external_id = "someone-else"
    elif case == "no_denial":
        job.error_reason = "Indexer HTTP 429"
    elif case == "blacklisted":
        link.blacklisted_reason = "failed"
    elif case == "still_denied":
        err = refusal(503)
        err.response = httpx.Response(
            503,
            json={"descriptor_error": "upstream", "source_status": 403},
            request=err.request,
        )
        peer.add_by_url.side_effect = err
    await db_session.commit()
    if case == "timeout":
        with pytest.raises(httpx.ReadTimeout):
            await service.retry_denied_submission(job.guid)
    else:
        assert not await service.retry_denied_submission(job.guid)
    if case == "still_denied":
        peer.add_by_url.assert_awaited_once()
        assert job.error_reason == "Indexer HTTP 403"
    else:
        peer.add_by_url.assert_not_called()
    assert job.status == ("Paused" if case == "manual_pause" else "pending")
    assert await db_session.scalar(select(func.count()).select_from(Download)) == 1
