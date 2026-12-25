"""A Play request can outlive the search and cross multiple task workers."""

from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from streamarr.modules.acquisition import tasks
from streamarr.modules.acquisition.services import acquisition
from streamarr.modules.downloads.clients.base import PLAY_NOW, PREFETCH
from streamarr.modules.downloads.clients.torrent_downloader import TorrentDownloader
from streamarr.modules.downloads.clients.usenet_downloader import UsenetDownloader
from streamarr.modules.downloads.models.downloader import Downloader
from streamarr.modules.downloads.services import download_control, download_status
from streamarr.modules.downloads.services.download import DownloadService
from streamarr.modules.downloads.services.downloader import DownloaderService
from streamarr.modules.playback.services import play

pytestmark = pytest.mark.asyncio


@pytest.fixture
def priority_cache(monkeypatch):
    keys = {}

    async def put(key, value, *, ex, nx=False):
        assert 0 < ex <= 900
        if not nx or key not in keys:
            keys[key] = value

    redis = SimpleNamespace(set=put, get=AsyncMock(side_effect=keys.get))
    monkeypatch.setattr(download_status, "get_redis", AsyncMock(return_value=redis))
    return keys


@pytest.mark.parametrize("linked", [True, False])
async def test_play_precedes_search_and_only_boosts_the_requested_item(
    monkeypatch, priority_cache, linked
):
    media = uuid4()
    monkeypatch.setattr(play, "local_source", AsyncMock(return_value=None))
    monkeypatch.setattr(play, "current_download", AsyncMock(return_value=None))
    monkeypatch.setattr(play, "release_flags", AsyncMock(return_value=(linked, linked)))
    monkeypatch.setattr(play, "_limit_error", AsyncMock(return_value=None))
    monkeypatch.setattr(acquisition, "instant", AsyncMock(return_value=True))
    enqueue = AsyncMock()
    task = (
        tasks.auto_download_media_item if linked else tasks.search_media_item_releases
    )
    monkeypatch.setattr(task, "kiq", enqueue, raising=False)
    action = await play.resolve_play_action(
        None, SimpleNamespace(title="Record", media_type="MOVIES"), media
    )
    assert action.status == ("downloading" if linked else "searching")
    enqueue.assert_awaited_once()
    assert len(priority_cache) == 1
    job_id = uuid4()
    client = AsyncMock()
    client.add_by_url.return_value = {"job_id": str(job_id)}
    await DownloadService._submit(client, "background", uuid4(), job_id)
    client.add_by_url.assert_awaited_once_with("background", job_id=str(job_id))
    for link in ("first", "replacement"):
        await DownloadService._submit(client, link, media, job_id)
        client.add_by_url.assert_awaited_with(
            link, job_id=str(job_id), priority=PLAY_NOW
        )
    priority_cache.clear()
    assert not await download_status.playback_requested(media)


async def test_existing_job_is_promoted_once_and_never_resubmitted(
    monkeypatch, priority_cache
):
    client = AsyncMock()
    client.get_control.return_value = {"paused": False}
    client.promote_job.return_value = True
    monkeypatch.setattr(DownloaderService, "get_client", lambda _: client)
    media = uuid4()
    job = SimpleNamespace(
        status="Queued",
        external_id=str(uuid4()),
        downloader=Downloader(type="usenet_downloader", guid=uuid4()),
    )
    assert await download_control.playback_download_phase(job) == "queued"
    assert not priority_cache
    client.promote_job.assert_not_called()
    for _ in range(3):
        await download_control.prioritize_playback(media, job)
    client.promote_job.assert_awaited_once_with(job.external_id, priority=PLAY_NOW)
    client.add_by_url.assert_not_called()
    client.resume_job.assert_not_called()
    assert await download_status.playback_requested(media)


@pytest.mark.parametrize("status", ["Paused", "Failed", "Imported", "Completed"])
async def test_manual_pauses_and_terminal_states_are_untouched(priority_cache, status):
    await download_control.prioritize_playback(uuid4(), SimpleNamespace(status=status))
    assert not priority_cache


async def test_pending_and_unreachable_downloaders_are_safe(
    monkeypatch, priority_cache
):
    assert not priority_cache
    job = SimpleNamespace(
        status="pending",
        external_id=None,
        downloader=Downloader(type="torrent_downloader", guid=uuid4()),
    )
    media = uuid4()
    client = AsyncMock()
    client.promote_job.side_effect = TimeoutError
    monkeypatch.setattr(DownloaderService, "get_client", lambda _: client)
    await download_control.prioritize_playback(media, job)
    client.promote_job.assert_not_called()
    assert await download_status.playback_requested(media)
    job.external_id = str(uuid4())
    job.status = "Downloading"
    await download_control.prioritize_playback(media, job)
    client.close.assert_awaited_once()
    client.add_by_url.assert_not_called()
    client.promote_job.assert_awaited_once_with(job.external_id, priority=PLAY_NOW)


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


@pytest.mark.parametrize("kind", ["usenet_downloader", "torrent_downloader"])
@pytest.mark.usefixtures("priority_cache")
async def test_existing_prefetch_can_be_promoted_to_play_once(monkeypatch, kind):
    media = uuid4()
    job = SimpleNamespace(
        status="Queued",
        external_id=str(uuid4()),
        downloader=Downloader(type=kind, guid=uuid4()),
    )
    client = AsyncMock()
    client.promote_job.return_value = True
    monkeypatch.setattr(DownloaderService, "get_client", lambda _: client)
    for level in (PREFETCH, PREFETCH, PLAY_NOW, PREFETCH, PLAY_NOW):
        await download_control.prioritize_playback(media, job, priority=level)
    assert [c.kwargs["priority"] for c in client.promote_job.await_args_list] == [9, 10]
    client.add_by_url.assert_not_called()
    assert await download_status.playback_requested(media)


@pytest.mark.usefixtures("priority_cache")
async def test_prefetch_does_not_overwrite_pending_play():
    media = uuid4()
    await download_control.prioritize_playback(media)
    await download_control.prioritize_playback(media, priority=PREFETCH)
    assert await download_status.requested_priority(media) == PLAY_NOW
    assert await download_status.requested_priority(uuid4()) is None


@pytest.mark.parametrize("promotion_times_out", [False, True])
@pytest.mark.usefixtures("priority_cache")
async def test_play_during_prefetch_submission_keeps_one_job(promotion_times_out):
    media, job = uuid4(), uuid4()
    await download_control.prioritize_playback(media, priority=PREFETCH)

    async def accept(_link, **kwargs):
        assert kwargs["priority"] == PREFETCH
        await download_control.prioritize_playback(media)
        return {"job_id": str(job)}

    client = AsyncMock()
    client.add_by_url.side_effect = accept
    if promotion_times_out:
        client.promote_job.side_effect = TimeoutError
    assert await DownloadService._submit(client, "test", media, job) == str(job)
    client.add_by_url.assert_awaited_once()
    client.promote_job.assert_awaited_once_with(str(job), priority=PLAY_NOW)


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
