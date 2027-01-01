"""A Play request can outlive the search and cross multiple task workers."""

from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.acquisition import tasks
from streamarr.modules.acquisition.services import policy, search_dispatch
from streamarr.modules.acquisition.services.auto_download import AutoDownloadService
from streamarr.modules.downloads.clients.base import PLAY_NOW, PREFETCH, JobFinished
from streamarr.modules.downloads.clients.torrent_downloader import TorrentDownloader
from streamarr.modules.downloads.clients.usenet_downloader import UsenetDownloader
from streamarr.modules.downloads.models.downloader import Downloader
from streamarr.modules.downloads.models.downloads import Download
from streamarr.modules.downloads.services import download_control
from streamarr.modules.downloads.services.download import DownloadService
from streamarr.modules.downloads.services.downloader import DownloaderService
from streamarr.modules.playback.services import play

pytestmark = pytest.mark.asyncio


async def saved_job(db, *, status="Queued", kind="usenet_downloader", priority=5):
    target = Downloader(
        guid=uuid4(),
        type=kind,
        label=kind,
        host="http://example.test",
        ssl=False,
        verify_ssl=True,
    )
    job = Download(
        guid=uuid4(),
        downloader=target,
        status=status,
        title="Test",
        type="movie",
        priority=priority,
    )
    if status != "pending":
        job.external_id = str(job.guid)
    db.add(job)
    await db.commit()
    return job


async def test_retry_reads_priority_from_database_without_cache(db_session):
    job = await saved_job(db_session, status="pending", priority=PREFETCH)
    client = AsyncMock()
    client.add_by_url.side_effect = TimeoutError
    with pytest.raises(TimeoutError):
        await DownloadService._submit(client, "test", job)
    await db_session.refresh(job)
    client.add_by_url.side_effect = None
    client.add_by_url.return_value = {"job_id": str(job.guid)}
    await DownloadService._submit(client, "test", job)
    assert client.add_by_url.await_count == 2
    for call in client.add_by_url.await_args_list:
        assert call.kwargs == {"priority": PREFETCH, "job_id": str(job.guid)}


@pytest.mark.parametrize("replay", [False, True])
@pytest.mark.parametrize("code", [400, 413, 422, 429, 503, None])
async def test_definitive_rejection_and_ambiguous_retry(monkeypatch, replay, code):

    db = AsyncMock()
    service = DownloadService(db)
    first = Downloader(type="usenet_downloader", guid=uuid4())
    second = Downloader(type="usenet_downloader", guid=uuid4())
    identifier = uuid4()
    job = Download(guid=identifier, status="pending", downloader_id=first.guid)
    if replay:
        from datetime import UTC, datetime

        job.dispatch_started_at = datetime.now(UTC).replace(tzinfo=None)
        job.external_id = str(identifier)
    db.scalar.return_value = job
    client = AsyncMock()
    link = SimpleNamespace(
        link="test", release=SimpleNamespace(media_item_guid=uuid4())
    )
    if code is None:
        error = httpx.ConnectError("unavailable")
    else:
        request = httpx.Request("POST", "https://example.test")
        error = httpx.HTTPStatusError(
            "refused", request=request, response=httpx.Response(code)
        )
    submit = AsyncMock(side_effect=error)
    reject = AsyncMock()
    monkeypatch.setattr(service, "_submit", submit)
    monkeypatch.setattr(service, "get_downloader_client", lambda target: client)
    monkeypatch.setattr(service, "mark_as_failed", reject)
    await service._dispatch_pending(job, link, [first, second])
    assert (
        submit.await_count
        == client.close.await_count
        == (2 if code is None and not replay else 1)
    )
    assert reject.await_count == int(not replay and code in {400, 413, 422})
    if replay or code is not None:
        assert job.downloader_id == first.guid
        assert job.external_id == str(identifier)
        assert job.dispatch_started_at is not None
    else:
        assert job.dispatch_started_at is None
        assert job.external_id is None


@pytest.mark.parametrize("linked", [True, False])
async def test_play_precedes_search_and_only_boosts_the_requested_item(
    monkeypatch, linked
):
    media = uuid4()
    monkeypatch.setattr(play, "local_source", AsyncMock(return_value=None))
    monkeypatch.setattr(play, "current_download", AsyncMock(return_value=None))
    monkeypatch.setattr(play, "release_flags", AsyncMock(return_value=(linked, linked)))
    monkeypatch.setattr(play, "download_limit_error", AsyncMock(return_value=None))
    monkeypatch.setattr(policy, "instant", AsyncMock(return_value=True))
    claim = AsyncMock()
    search = AsyncMock()
    plan = SimpleNamespace(item=SimpleNamespace(media_type="BOOKS"), release=None)
    monkeypatch.setattr(
        AutoDownloadService, "plan_download", AsyncMock(return_value=plan)
    )
    monkeypatch.setattr(AutoDownloadService, "queue_plan", claim)
    monkeypatch.setattr(tasks.search_media_item_releases, "kiq", search)
    action = await play.resolve_play_action(
        None, SimpleNamespace(title="Record", media_type="MOVIES"), media
    )
    assert action.status == ("downloading" if linked else "searching")
    if linked:
        search.assert_not_awaited()
        claim.assert_awaited_once()
        assert claim.await_args.kwargs["priority"] == PLAY_NOW
        assert not await search_dispatch.active(media)
    else:
        claim.assert_not_awaited()
        search.assert_awaited_once()
        assert "priority" not in search.await_args.kwargs
        assert await search_dispatch.active(media)


@pytest.mark.parametrize("kind", ["usenet_downloader", "torrent_downloader"])
async def test_promotions_only_move_up_and_never_resubmit(
    db_session, monkeypatch, kind
):
    job = await saved_job(db_session, kind=kind)
    client = AsyncMock()
    client.get_control.return_value = {"paused": False}
    monkeypatch.setattr(DownloaderService, "get_client", lambda _: client)
    assert await download_control.playback_download_phase(job) == "queued"
    for level in (PREFETCH, PREFETCH, PLAY_NOW, PREFETCH, PLAY_NOW):
        await download_control.prioritize_playback(db_session, job, priority=level)
    assert [c.kwargs["priority"] for c in client.promote_job.await_args_list] == [9, 10]
    await db_session.refresh(job)
    assert job.priority == PLAY_NOW
    client.add_by_url.assert_not_called()
    client.resume_job.assert_not_called()


@pytest.mark.parametrize("status", ["Paused", "Failed", "Imported", "Completed"])
async def test_manual_pauses_and_terminal_states_are_untouched(db_session, status):
    job = await saved_job(db_session, status=status)
    await download_control.prioritize_playback(db_session, job)
    await db_session.refresh(job)
    assert job.priority == 5


@pytest.mark.parametrize(
    ("resumed", "expected"), [("queued", "queued"), ("downloading", "Downloading")]
)
async def test_manual_pause_is_effective_before_the_next_poll(
    db_session, monkeypatch, resumed, expected
):
    job = await saved_job(db_session, status="Downloading", priority=PREFETCH)
    job.speed_bps = 100
    client = AsyncMock()
    client.pause_download.return_value = {"id": job.external_id, "status": "paused"}
    client.resume_job.return_value = {"id": job.external_id, "status": resumed}
    monkeypatch.setattr(DownloaderService, "get_client", lambda _: client)
    service = DownloadService(db_session)
    await service.pause(job.guid)
    await download_control.prioritize_playback(db_session, job)
    assert (job.status, job.speed_bps, job.priority) == ("Paused", 0, PREFETCH)
    client.promote_job.assert_not_called()
    client.resume_job.assert_not_called()
    await service.resume(job.guid)
    assert job.status == expected
    await download_control.prioritize_playback(db_session, job)
    client.promote_job.assert_awaited_once_with(job.external_id, priority=PLAY_NOW)


async def test_pending_promoted_before_submission(db_session, monkeypatch):
    job = await saved_job(db_session, status="pending", priority=PREFETCH)
    client = AsyncMock()
    monkeypatch.setattr(DownloaderService, "get_client", lambda _: client)
    await download_control.prioritize_playback(db_session, job)
    client.promote_job.assert_not_called()
    await db_session.refresh(job)
    assert job.priority == PLAY_NOW
    client.add_by_url.return_value = {"job_id": str(job.guid)}
    await DownloadService._submit(client, "test", job)
    client.add_by_url.assert_awaited_once_with(
        "test", job_id=str(job.guid), priority=PLAY_NOW
    )


async def test_missed_promotion_is_retried_on_live_poll(db_session, monkeypatch):
    job = await saved_job(db_session, kind="torrent_downloader", priority=PREFETCH)
    target = job.downloader
    client = AsyncMock()
    client.promote_job.side_effect = [TimeoutError, True]
    monkeypatch.setattr(DownloaderService, "get_client", lambda _: client)
    await download_control.prioritize_playback(db_session, job)
    await db_session.refresh(job)
    assert job.priority == PLAY_NOW
    service = DownloadService(db_session)
    for status, actual in [
        ("Paused", PREFETCH),
        ("Queued", PREFETCH),
        ("Downloading", PLAY_NOW),
    ]:
        client.get_downloads.return_value = [
            {"external_id": job.external_id, "status": status, "priority": actual}
        ]
        await service.update_downloads_from_client(target, client)
    assert client.promote_job.await_count == 2
    client.promote_job.assert_awaited_with(job.external_id, priority=PLAY_NOW)
    client.add_by_url.assert_not_called()
    client.resume_job.assert_not_called()


@pytest.mark.parametrize("cls", [UsenetDownloader, TorrentDownloader])
async def test_internal_priority_payloads(monkeypatch, cls):
    job = str(uuid4())
    client = cls("http://downloader.invalid")
    request = AsyncMock(return_value={"id": job, "priority": 10})
    monkeypatch.setattr(client, "_request", request)
    try:
        response = await client.add_by_url(
            "https://indexer.invalid/grab/123", priority=PLAY_NOW, job_id=job
        )
        assert response["job_id"] == job
        assert request.await_args.kwargs["json"]["job_id"] == job
        assert request.await_args.kwargs["json"]["priority"] == 10
        assert await client.promote_job(job)
        request.assert_awaited_with(
            "POST", f"/api/jobs/{job}/promote", params={"priority": "play_now"}
        )
        request.return_value = {"id": job, "priority": 9}
        assert await client.promote_job(job, priority=PREFETCH)
        request.assert_awaited_with(
            "POST", f"/api/jobs/{job}/promote", params={"priority": "prefetch"}
        )
        with pytest.raises(ValueError):
            await client.promote_job("../invalid")
        assert request.await_count == 3
    finally:
        await client.close()


@pytest.mark.parametrize("cls", [UsenetDownloader, TorrentDownloader])
@pytest.mark.parametrize("ack", [{}, {"id": "different"}])
async def test_job_acknowledgement_has_to_match_submission(monkeypatch, cls, ack):
    client = cls("http://downloader.invalid")
    monkeypatch.setattr(client, "_request", AsyncMock(return_value=ack))
    try:
        with pytest.raises(ValueError, match="Unexpected job ID"):
            await client.add_by_url("https://indexer.invalid/grab/123", job_id=uuid4())
    finally:
        await client.close()


async def test_torrent_pause_failure_keeps_the_transfer_running(
    db_session, monkeypatch
):
    job = await saved_job(db_session, kind="torrent_downloader", status="Downloading")
    job.speed_bps = 1234
    await db_session.commit()
    client = DownloaderService.get_client(job.downloader)
    client._request = AsyncMock(
        return_value={"id": job.external_id, "status": "downloading"}
    )
    monkeypatch.setattr(DownloaderService, "get_client", lambda _: client)
    service = DownloadService(db_session)
    with pytest.raises(ValueError):
        await service.pause(job.guid)
    await db_session.refresh(job)
    assert (job.status, job.speed_bps) == ("Downloading", 1234)


@pytest.mark.parametrize("pause", [True, False])
@pytest.mark.parametrize("final", ["Completed", "Imported", "Failed", "Cancelled"])
async def test_late_command_cannot_undo_a_finished_transfer(
    db_session, test_db_engine, monkeypatch, pause, final
):
    job = await saved_job(db_session, status="Downloading" if pause else "Paused")
    receipt = {"attempt": 1, "files": ["test.mkv"]} if final == "Completed" else None

    async def delayed_ack(job_id):
        # The webhook commits on another connection before the HTTP reply arrives.
        async with AsyncSession(test_db_engine) as other:
            finished = await other.get(Download, job.guid)
            finished.status = final
            finished.progress = 100
            finished.import_receipt = receipt
            await other.commit()
        return {"id": job_id, "status": "paused" if pause else "queued"}

    client = AsyncMock()
    client.pause_download.side_effect = client.resume_job.side_effect = delayed_ack
    monkeypatch.setattr(DownloaderService, "get_client", lambda _: client)
    service = DownloadService(db_session)
    change = service.pause if pause else service.resume
    with pytest.raises(JobFinished) as exc:
        await change(job.guid)
    assert exc.value.status == final.lower()
    client.close.assert_awaited_once()
    await db_session.refresh(job)
    assert (job.status, job.progress, job.import_receipt) == (final, 100, receipt)


async def test_pause_reply_is_scoped_to_the_original_external_job(
    db_session, test_db_engine, monkeypatch
):
    job = await saved_job(db_session, status="Downloading")
    new_id = str(uuid4())

    async def replace(job_id):
        async with AsyncSession(test_db_engine) as other:
            replacement = await other.get(Download, job.guid)
            replacement.external_id = new_id
            replacement.speed_bps = 123
            await other.commit()
        return {"id": job_id, "status": "paused"}

    client = AsyncMock()
    client.pause_download.side_effect = replace
    monkeypatch.setattr(DownloaderService, "get_client", lambda _: client)
    with pytest.raises(ValueError):
        await DownloadService(db_session).pause(job.guid)
    await db_session.refresh(job)
    assert (job.external_id, job.status, job.speed_bps) == (new_id, "Downloading", 123)
