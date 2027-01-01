"""Tests for the queue-level download control (/api/downloads/overview, /control/*)."""

import asyncio
import uuid
from unittest.mock import AsyncMock

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.downloads.models.downloader import Downloader
from streamarr.modules.downloads.models.downloads import Download
from streamarr.modules.downloads.services.download_control import (
    DownloadControlService,
    playback_download_phase,
)
from streamarr.modules.downloads.services.downloader import DownloaderService
from streamarr.modules.media.models.media import (
    MediaItem,
    MediaRelease,
    MediaReleaseLink,
    MediaType,
)
from streamarr.modules.playback.services.availability import check_availability
from streamarr.modules.playback.services.play import resolve_play_action


class StubClient:
    """Minimal downloader client that records the queue calls."""

    def __init__(self, *, paused: bool = False, limit: int | None = None):
        self.paused = paused
        self.limit = limit
        self.calls: list[str] = []
        self.closed = False
        self.jobs = [
            {
                "id": "job-1",
                "name": "Some.Release.1080p",
                "status": "downloading",
                "progress": 42.5,
                "speed_bps": 3_000_000,
                "downloaded_bytes": 400_000_000,
                "total_bytes": 1_000_000_000,
            },
            {
                "id": "job-2",
                "name": "Other.Release.2160p",
                "status": "queued",
                "progress": 0,
                "speed_bps": 0,
                "downloaded_bytes": 0,
                "total_bytes": 2_000_000_000,
            },
        ]

    async def get_control(self):
        return {"paused": self.paused, "speed_limit_kbps": self.limit}

    async def get_downloads(self):
        return list(self.jobs)

    async def pause_queue(self):
        self.calls.append("pause")
        self.paused = True

    async def resume_queue(self):
        self.calls.append("resume")
        self.paused = False

    async def set_speedlimit(self, limit):
        self.calls.append(f"limit:{limit}")
        self.limit = limit

    async def close(self):
        self.closed = True


@pytest.fixture
async def stub_downloader(db_session: AsyncSession, monkeypatch):
    """One configured usenet downloader plus its stub client."""
    downloader = Downloader(
        guid=uuid.uuid4(),
        label="Streamarr Usenet",
        host="http://usenet:3000",
        api_key=None,
        type="usenet_downloader",
        ssl=False,
        verify_ssl=True,
    )
    db_session.add(downloader)
    await db_session.commit()

    stub = StubClient()
    stub.guid = downloader.guid
    # get_client is a staticmethod on the service.
    monkeypatch.setattr(
        DownloaderService, "get_client", staticmethod(lambda _downloader: stub)
    )
    return stub


class TestPlaybackQueueState:
    async def test_episode_search_then_play_reserves_just_one_download(
        self, client, db_session, stub_downloader, user_headers, monkeypatch
    ):
        from streamarr.modules.acquisition import tasks
        from streamarr.modules.acquisition.services import search_dispatch
        from streamarr.modules.downloads.clients.base import PLAY_NOW
        from streamarr.modules.downloads.tasks import add_show_download
        from streamarr.modules.playback.queries import current_download

        search, dispatch = AsyncMock(), AsyncMock()
        monkeypatch.setattr(tasks.search_media_item_releases, "kiq", search)
        monkeypatch.setattr(add_show_download, "kiq", dispatch)
        series = MediaItem(
            guid=uuid.uuid4(), title="Fixture", media_type=MediaType.SHOWS
        )
        season = MediaItem(
            guid=uuid.uuid4(),
            title="Season",
            media_type=MediaType.SEASONS,
            parent_guid=series.guid,
            sequence_number=1,
        )
        episode = MediaItem(
            guid=uuid.uuid4(),
            title="Pilot",
            media_type=MediaType.EPISODES,
            parent_guid=season.guid,
            sequence_number=1,
        )
        db_session.add_all([series, season, episode])
        await db_session.commit()
        play = f"/api/play/{episode.guid}"
        poll = f"/api/media/{episode.guid}/availability"
        first = await client.post(play, headers=user_headers)
        assert first.status_code == 200
        assert first.json()["download_phase"] == "searching"
        assert (await client.get(poll, headers=user_headers)).json()[
            "status"
        ] == "searching"
        search.assert_awaited_once()
        dispatch.assert_not_awaited()

        db_session.add(
            MediaRelease(
                guid=uuid.uuid4(),
                media_item_guid=episode.guid,
                title="Fixture.S01E01.German.1080p.BluRay",
                release_metadata={"source": "bluray", "resolution": "1080p"},
                links=[
                    MediaReleaseLink(
                        guid=uuid.uuid4(),
                        link_type="nzb",
                        link="https://example.invalid/episode",
                    )
                ],
            )
        )
        await db_session.commit()
        await search_dispatch.finished(
            episode.guid, search.await_args.kwargs["search_ticket"]
        )
        found = (await client.get(poll, headers=user_headers)).json()
        assert found["status"] == "downloadable"
        assert await current_download(db_session, episode.guid) is None
        for _ in range(2):
            assert (await client.post(play, headers=user_headers)).json()[
                "status"
            ] == "downloading"
        assert (await current_download(db_session, episode.guid)).priority == PLAY_NOW
        dispatch.assert_awaited_once()
        search.assert_awaited_once()

    async def test_play_waits_only_for_a_real_claim(
        self, client, db_session, stub_downloader, test_user, user_headers, monkeypatch
    ):
        """A usable URL can still be disallowed by the movie profile."""
        from streamarr.modules.acquisition import tasks
        from streamarr.modules.acquisition.services.quality_profile import (
            default_profile,
        )
        from streamarr.modules.downloads.clients.base import PLAY_NOW
        from streamarr.modules.downloads.tasks import add_download
        from streamarr.modules.playback.queries import current_download
        from streamarr.modules.settings.services.store import SettingsService

        profile = default_profile(MediaType.MOVIES)
        cam = next(q for q in profile.items if q.id == "cam")
        cam.allowed = False
        settings = SettingsService(db_session)
        await settings.set("quality.profile.movies", profile.model_dump(mode="json"))
        movie = MediaItem(title="Fixture", media_type=MediaType.MOVIES)
        db_session.add(movie)
        await db_session.flush()
        link = MediaReleaseLink(
            guid=uuid.uuid4(), link_type="nzb", link="https://example.invalid/fixture"
        )
        db_session.add(
            MediaRelease(
                guid=uuid.uuid4(),
                media_item_guid=movie.guid,
                title="Fixture.1080p.CAM",
                release_metadata={"source": "cam", "resolution": "1080p"},
                links=[link],
            )
        )
        await db_session.commit()
        for task in (
            tasks.search_media_item_releases,
            tasks.auto_download_media_item,
            add_download,
        ):
            monkeypatch.setattr(task, "kiq", AsyncMock())

        async def play(confirmed=None):
            response = await client.post(
                f"/api/play/{movie.guid}",
                headers=user_headers,
                params={"confirmed_quality": str(confirmed)} if confirmed else {},
            )
            assert response.status_code == 200
            return response.json()

        async def poll():
            response = await client.get(
                f"/api/media/{movie.guid}/availability", headers=user_headers
            )
            assert response.status_code == 200
            return response.json()

        assert (await play())["status"] == "no-release"
        assert (await poll())["status"] != "downloading"
        assert await current_download(db_session, movie.guid) is None
        add_download.kiq.assert_not_awaited()

        cam.allowed = True
        await settings.set("quality.profile.movies", profile.model_dump(mode="json"))
        warning = await play()
        assert warning["status"] == "confirm_quality"
        assert warning["quality_warning"] == {
            "source_id": str(link.media_release_guid),
            "kind": "cam",
            "download": True,
        }
        assert "https://" not in str(warning)
        assert (await play(uuid.uuid4()))["status"] == "confirm_quality"
        assert await current_download(db_session, movie.guid) is None
        add_download.kiq.assert_not_awaited()
        assert (await play(link.media_release_guid))["status"] == "downloading"
        assert (await play())["status"] == "downloading"
        job = await current_download(db_session, movie.guid)
        assert job.priority == PLAY_NOW
        job.status, job.progress, job.speed_bps = "Downloading", 36.2, 11_000_000
        await db_session.commit()
        for state in (await poll(), await play()):
            assert state["download_progress"] == 36.2
            assert state["download_speed_bps"] == 11_000_000
        job.external_id = str(uuid.uuid4())
        await db_session.commit()
        stub_downloader.get_processing = AsyncMock(
            return_value={"phase": "extracting", "progress": 71}
        )
        for state in (await poll(), await play()):
            assert state["download_phase"] == "extracting"
            assert state["download_progress"] == 71
            assert not state.get("download_speed_bps")
        stub_downloader.get_processing.side_effect = TimeoutError
        fallback = await poll()
        assert fallback["download_phase"] == "downloading"
        assert fallback["download_progress"] == 36.2
        job.status = "Paused"
        await db_session.commit()
        for state in (await poll(), await play()):
            assert state["download_phase"] == "paused"
            assert not state.get("download_speed_bps")
        add_download.kiq.assert_awaited_once_with(
            str(link.guid), str(test_user.guid), str(job.guid)
        )
        tasks.search_media_item_releases.kiq.assert_not_awaited()
        tasks.auto_download_media_item.kiq.assert_not_awaited()

    async def test_play_and_poll_expose_global_pause_without_changing_job(
        self, db_session, stub_downloader
    ):
        item_id, release_id, link_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        db_session.add(
            MediaItem(guid=item_id, media_type=MediaType.SONGS, title="Song")
        )
        await db_session.flush()
        db_session.add(
            MediaRelease(guid=release_id, media_item_guid=item_id, title="EP")
        )
        await db_session.flush()
        db_session.add(
            MediaReleaseLink(
                guid=link_id, media_release_guid=release_id, link_type="nzb", link="a"
            )
        )
        await db_session.flush()
        db_session.add(
            Download(
                title="EP",
                type="SONGS",
                downloader_id=stub_downloader.guid,
                status="Queued",
                media_release_link_guid=link_id,
            )
        )
        await db_session.commit()
        db_session.expire_all()
        item = await db_session.get(MediaItem, item_id)
        stub_downloader.paused = True
        stub_downloader.get_control = AsyncMock(wraps=stub_downloader.get_control)
        stub_downloader.get_downloads = AsyncMock()
        play = await resolve_play_action(db_session, item, item_id)
        poll = await check_availability(db_session, item, uuid.uuid4())
        for result in (play, poll):
            assert result.status == "downloading"
            assert result.download_phase == "paused"
            assert result.download_status == "Queued"
        stub_downloader.get_control.assert_awaited_once()
        stub_downloader.get_downloads.assert_not_called()
        assert stub_downloader.closed and not stub_downloader.calls
        await DownloadControlService(db_session).resume_all()
        poll = await check_availability(db_session, item, uuid.uuid4())
        assert poll.download_phase == "queued"
        assert stub_downloader.calls == ["resume"]

    async def test_control_error_falls_back_to_job_phase(
        self, db_session, stub_downloader
    ):
        stub_downloader.get_control = AsyncMock(side_effect=TimeoutError)
        client = await db_session.get(Downloader, stub_downloader.guid)
        job = Download(downloader=client, status="Downloading")
        assert await playback_download_phase(job) == "downloading"
        assert stub_downloader.closed
        job.status = "Completed"
        assert await playback_download_phase(job) == "importing"
        job.status = "Paused"
        assert await playback_download_phase(job) == "paused"
        stub_downloader.get_control.assert_awaited_once()


class TestDownloadOverview:
    async def test_parallel_snapshot_can_recover_one_missing_queue(
        self, db_session, monkeypatch, stub_downloader
    ):
        torrent = Downloader(
            guid=uuid.uuid4(),
            label="Torrent",
            host="http://torrent:3000",
            type="torrent_downloader",
            ssl=False,
            verify_ssl=True,
        )
        db_session.add(torrent)
        await db_session.flush()
        # Ignore the stale count of a healthy queue, even during a partial outage.
        for owner in [torrent.guid, stub_downloader.guid]:
            db_session.add(
                Download(
                    guid=uuid.uuid4(),
                    title="Persisted",
                    type="movie",
                    downloader_id=owner,
                    status="Paused",
                    external_id=str(uuid.uuid4()),
                )
            )
        await db_session.commit()
        other = StubClient()
        monkeypatch.setattr(
            DownloaderService,
            "get_client",
            staticmethod(
                lambda row: other if row.guid == torrent.guid else stub_downloader
            ),
        )
        started = asyncio.Event()
        original = stub_downloader.get_downloads

        async def first():
            await started.wait()
            return await original()

        async def offline():
            started.set()
            raise TimeoutError("private endpoint")

        stub_downloader.get_downloads = first
        other.get_downloads = offline
        service = DownloadControlService(db_session)
        async with asyncio.timeout(2):
            overview = await service.overview()
        assert overview["counts"] == {"downloading": 1, "queued": 1, "paused": 1}
        assert overview["speed_bps"] == 3_000_000
        assert len(overview["jobs"]) == 2
        assert other.closed and stub_downloader.closed
        assert "private endpoint" not in str(overview)
        other.get_downloads = AsyncMock(return_value=[])
        recovered = await service.overview()
        assert recovered["counts"] == {"downloading": 1, "queued": 1, "paused": 0}
        assert not any(d["error"] for d in recovered["downloaders"])

    async def test_cancellation_releases_the_http_client(
        self, db_session, stub_downloader
    ):
        started = asyncio.Event()

        async def offline():
            started.set()
            await asyncio.Event().wait()

        stub_downloader.get_downloads = offline
        task = asyncio.create_task(DownloadControlService(db_session).overview())
        await asyncio.wait_for(started.wait(), 2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert stub_downloader.closed

    async def test_running_jobs_sorted_by_progress_before_limit(
        self, client, admin_headers, stub_downloader
    ):
        stub_downloader.jobs = [
            {"id": "c", "status": "downloading", "progress": 10, "speed_bps": 900},
            {"id": "b", "status": "downloading", "progress": 90, "speed_bps": 500},
            {"id": "a", "status": "in_progress", "progress": 90, "speed_bps": 1},
            {"id": "d", "status": "paused", "progress": 99},
        ]
        for speed in (1, 1000):
            stub_downloader.jobs[2]["speed_bps"] = speed
            response = await client.get(
                "/api/downloads/overview?limit=2", headers=admin_headers
            )
            assert [job["id"] for job in response.json()["jobs"]] == ["a", "b"]

    async def test_unlimited_dashboard_resolves_running_jobs(
        self, client, admin_headers, stub_downloader, db_session
    ):
        stub_downloader.jobs[0]["name"] = "a" * 32
        db_session.add(
            Download(
                title="Example Movie",
                type="MOVIES",
                downloader_id=stub_downloader.guid,
                external_id="job-1",
                status="downloading",
            )
        )
        await db_session.commit()
        response = await client.get("/api/downloads/overview", headers=admin_headers)
        assert response.status_code == 200
        running, queued = response.json()["jobs"]
        assert running["name"] == "Example Movie"
        assert running["id"] == "job-1"
        assert queued["name"] == stub_downloader.jobs[1]["name"]

    async def test_overview_reports_rate_and_jobs(
        self, client: AsyncClient, admin_headers, stub_downloader
    ):
        resp = await client.get("/api/downloads/overview", headers=admin_headers)
        assert resp.status_code == 200
        data = resp.json()

        # Aggregate rate counts only the downloading job.
        assert data["speed_bps"] == 3_000_000
        assert data["paused"] is False
        assert len(data["jobs"]) == 2
        assert data["jobs"][0]["status"] == "downloading"
        assert data["jobs"][0]["speed_bps"] == 3_000_000
        assert data["downloaders"][0]["reachable"] is True
        assert data["downloaders"][0]["label"] == "Streamarr Usenet"
        # The stub client must be closed again, otherwise the HTTP session leaks.
        assert stub_downloader.closed is True

    async def test_processing_keeps_transfer_counts_but_only_sums_network_traffic(
        self, client: AsyncClient, admin_headers, stub_downloader
    ):
        first, second = stub_downloader.jobs
        first["processing"] = {
            "phase": "extracting",
            "progress": 25,
            "processed_bytes": 125,
            "total_bytes": 500,
        }
        second.update(status="downloading", speed_bps=222, progress=12)
        response = await client.get("/api/downloads/overview", headers=admin_headers)
        data = response.json()
        assert data["speed_bps"] == 222
        assert data["counts"]["downloading"] == 2
        unpack, transfer = data["jobs"]
        assert unpack["processing"] == first["processing"]
        assert unpack["progress"] == 42.5
        assert unpack["speed_bps"] == 0
        assert "processing" not in transfer

        first["processing"] = {"phase": "recovering", "progress": 30}
        response = await client.get("/api/downloads/overview", headers=admin_headers)
        assert response.json()["speed_bps"] == 3_000_222
        stub_downloader.paused = True
        response = await client.get("/api/downloads/overview", headers=admin_headers)
        assert all("processing" not in job for job in response.json()["jobs"])
        assert response.json()["speed_bps"] == 0

    async def test_overview_survives_an_unreachable_downloader(
        self, client: AsyncClient, admin_headers, db_session: AsyncSession, monkeypatch
    ):
        db_session.add(
            Downloader(
                guid=uuid.uuid4(),
                label="Broken",
                host="http://nowhere",
                api_key="x",
                type="usenet_downloader",
                ssl=False,
                verify_ssl=True,
            )
        )
        await db_session.commit()

        class Broken:
            async def get_control(self):
                raise RuntimeError("connection refused")

            async def get_downloads(self):
                raise RuntimeError("connection refused")

            async def close(self):
                pass

        monkeypatch.setattr(
            DownloaderService, "get_client", staticmethod(lambda _d: Broken())
        )
        resp = await client.get("/api/downloads/overview", headers=admin_headers)

        assert resp.status_code == 200
        entry = resp.json()["downloaders"][0]
        assert entry["reachable"] is False
        assert entry["error"] == "Queue status unavailable"


class TestQueueControl:
    async def test_pause_and_resume_all(
        self, client: AsyncClient, admin_headers, stub_downloader
    ):
        resp = await client.post("/api/downloads/control/pause", headers=admin_headers)
        assert resp.status_code == 200
        assert resp.json()["downloaders"][0]["ok"] is True
        assert stub_downloader.calls == ["pause"]
        assert stub_downloader.paused is True

        resp = await client.post("/api/downloads/control/resume", headers=admin_headers)
        assert resp.status_code == 200
        assert stub_downloader.calls == ["pause", "resume"]
        assert stub_downloader.paused is False

    async def test_speed_limit_only_changes_the_selected_service(
        self, client, admin_headers, db_session, stub_downloader, monkeypatch
    ):
        torrent = Downloader(
            guid=uuid.uuid4(),
            label="Torrent",
            type="torrent_downloader",
            host="http://torrent:3000",
            ssl=False,
            verify_ssl=True,
        )
        db_session.add(torrent)
        await db_session.commit()
        other = StubClient(paused=True)
        services = {stub_downloader.guid: stub_downloader, torrent.guid: other}
        monkeypatch.setattr(
            DownloaderService, "get_client", staticmethod(lambda d: services[d.guid])
        )
        url = f"/api/downloaders/{torrent.guid}/speed-limit"
        for value in (5000, 16, 0):
            response = await client.put(
                url, headers=admin_headers, json={"kbps": value}
            )
            assert response.status_code == 200
            assert response.json() == {"speed_limit_kbps": value}
            assert other.limit == value and other.paused
        assert other.closed and stub_downloader.calls == []
        for body in (
            {"kbps": -1},
            {"kbps": "42"},
            {"kbps": False},
            {"kbps": 15},
            {"kbps": 976563},
            {"kbps": None},
            {},
        ):
            assert (
                await client.put(url, headers=admin_headers, json=body)
            ).status_code == 422
        assert other.calls == ["limit:5000", "limit:16", "limit:0"]
        usenet = f"/api/downloaders/{stub_downloader.guid}/speed-limit"
        assert (
            await client.put(usenet, headers=admin_headers, json={"kbps": 1})
        ).status_code == 200
        assert stub_downloader.calls == ["limit:1"]
        # The old endpoint may not update a second downloader by mistake.
        response = await client.post(
            "/api/downloads/control/speedlimit",
            headers=admin_headers,
            json={"kbps": 50},
        )
        assert response.status_code in (404, 405, 422)
        assert other.limit == 0 and stub_downloader.limit == 1

    async def test_speed_limit_is_admin_only(
        self, client, user_headers, admin_headers, stub_downloader
    ):
        url = f"/api/downloaders/{stub_downloader.guid}/speed-limit"
        assert (
            await client.put(url, headers=user_headers, json={"kbps": 100})
        ).status_code in (401, 403)
        unknown = f"/api/downloaders/{uuid.uuid4()}/speed-limit"
        assert (
            await client.put(unknown, headers=admin_headers, json={"kbps": 100})
        ).status_code == 404
        assert not stub_downloader.calls
        stub_downloader.set_speedlimit = AsyncMock(side_effect=TimeoutError)
        assert (
            await client.put(url, headers=admin_headers, json={"kbps": 100})
        ).status_code == 503
        assert stub_downloader.closed


async def test_paused_queue_preview_keeps_identity_and_full_counts(
    client, admin_headers, stub_downloader
):
    stub_downloader.paused = True
    job = stub_downloader.jobs[0]
    job["external_id"] = job.pop("id")
    response = await client.get(
        "/api/downloads/overview?limit=1", headers=admin_headers
    )
    data = response.json()
    assert data["counts"] == {"downloading": 0, "paused": 1, "queued": 1}
    assert data["speed_bps"] == 0
    assert len(data["jobs"]) == 1
    assert data["jobs"][0]["id"] == job["external_id"]
    assert data["jobs"][0]["paused_by_queue"] is True
    assert data["jobs"][0]["name"] == job["name"]


@pytest.mark.parametrize("target", ["usenet", "torrent"])
async def test_pause_resume_only_one_queue(
    client, db_session, admin_headers, monkeypatch, target
):
    import httpx

    import streamarr.infrastructure.storage.capacity as storage
    from streamarr.core.config import settings
    from streamarr.modules.downloads.service_auth import HEADER

    monkeypatch.setattr(
        settings, "downloader_webhook_secret", "disposable-downloader-secret"
    )
    monkeypatch.setattr(storage, "download_blockers", AsyncMock(return_value=[]))
    ids = {name: uuid.uuid4() for name in ("usenet", "torrent")}
    for name, guid in ids.items():
        db_session.add(
            Downloader(
                guid=guid,
                label=name,
                host=f"http://{name}-downloader:3000",
                type=f"{name}_downloader",
                verify_ssl=True,
            )
        )
    await db_session.commit()
    calls = []

    async def transport(_self, request, **_kwargs):
        assert request.url.host == f"{target}-downloader"
        assert request.headers[HEADER]
        calls.append(request.url.path)
        return httpx.Response(200, json={"paused": request.url.path.endswith("pause")})

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", transport)
    url = f"/api/downloads/control/{ids[target]}"
    response = await client.post(f"{url}/pause", headers=admin_headers)
    assert response.json() == {"paused": True}
    response = await client.post(f"{url}/resume", headers=admin_headers)
    assert response.json() == {"paused": False}
    monkeypatch.setattr(
        storage, "download_blockers", AsyncMock(return_value=[{"low": True}])
    )
    assert (
        await client.post(f"{url}/resume", headers=admin_headers)
    ).status_code == 409
    assert (
        await client.post(f"{url}/unknown", headers=admin_headers)
    ).status_code == 422
    assert calls == ["/api/control/pause", "/api/control/resume"]


async def test_storage_protection(client, admin_headers, monkeypatch):
    from streamarr.infrastructure.storage import capacity

    service = DownloadControlService(None)
    service.pause_all = AsyncMock()
    alerts = [{"name": "downloads", "level": "warning"}]
    monkeypatch.setattr(capacity, "storage_alerts", lambda: alerts)
    await service.protect_storage()
    service.pause_all.assert_not_awaited()
    alerts[0]["level"] = "critical"
    await service.protect_storage()
    service.pause_all.assert_awaited_once()
    for path in ["control/resume", f"{uuid.uuid4()}/resume"]:
        response = await client.post("/api/downloads/" + path, headers=admin_headers)
        assert response.status_code == 409


@pytest.mark.parametrize("kind", ["sabnzbd", "deluge"])
async def test_retired_jobs_remain_in_history_but_never_run(
    client, admin_headers, db_session, monkeypatch, kind
):
    from contextlib import asynccontextmanager
    from datetime import UTC, datetime, timedelta

    from streamarr.modules.downloads import tasks

    old = Downloader(
        guid=uuid.uuid4(), type=kind, label="Old", host="http://unused.invalid"
    )
    job = Download(
        guid=uuid.uuid4(),
        downloader_id=old.guid,
        title="Old job",
        type="movie",
        status="pending",
        external_id="old-id",
        created_at=datetime.now(UTC) - timedelta(days=1),
    )
    db_session.add_all([old, job])
    await db_session.commit()

    @asynccontextmanager
    async def session():
        yield db_session

    monkeypatch.setattr(tasks.sessionmanager, "session", session)
    monkeypatch.setattr(
        DownloaderService,
        "get_client",
        lambda _: pytest.fail("Retired service contacted"),
    )
    assert (await tasks.retry_stuck_downloads())["stuck"] == 0
    overview = await DownloadControlService(db_session).overview()
    assert overview["downloaders"] == [] and overview["counts"]["queued"] == 0
    response = await client.post(
        f"/api/downloads/{job.guid}/pause", headers=admin_headers
    )
    assert response.status_code == 404
    await db_session.refresh(job)
    assert job.status == "pending" and job.downloader_id == old.guid


@pytest.mark.parametrize("reason", ["Indexer HTTP 401", "Indexer HTTP 403"])
async def test_denial_requires_admin_and_retries_original_job_once(
    db_session, client, user_headers, admin_headers, monkeypatch, reason
):
    from sqlalchemy import func, select

    from streamarr.modules.downloads.services.download_control import (
        playback_download_state,
    )
    from tests.downloads.test_fast_recovery import timed_out

    _service, peer, job, target, link = await timed_out(db_session, monkeypatch)
    # A resubmitted job can be absent from the first live snapshot and have
    # no terminal result yet. Model both reads with the downloader's wire types.
    peer.get_downloads.return_value = []
    peer.get_job_results.return_value = {}
    monkeypatch.setattr(
        DownloaderService,
        "get_client",
        lambda d: peer if d.guid == target.guid else None,
    )
    job.error_reason = reason
    job.priority = 9
    job.downloader = target
    await db_session.commit()
    assert (await playback_download_state(job))["download_phase"] == "indexer_denied"
    url = f"/api/downloads/{job.guid}/retry-submission"
    assert (await client.post(url, headers=user_headers)).status_code == 403
    peer.add_by_url.assert_not_called()

    async def button():
        rows = (await client.get("/api/downloads", headers=admin_headers)).json()
        return next(r for r in rows if r["guid"] == str(job.guid))[
            "can_retry_submission"
        ]

    assert await button()
    assert (await client.post(url, headers=admin_headers)).status_code == 200
    assert (await client.post(url, headers=admin_headers)).status_code == 409
    peer.get_job.assert_awaited_once_with(str(job.guid))
    peer.add_by_url.assert_awaited_once_with(
        link.link, job_id=str(job.guid), priority=9
    )
    assert not await button()
    peer.get_job_results.assert_awaited_once_with([str(job.guid)])
    await db_session.refresh(job)
    assert job.status == "queued" and job.error_reason is None
    assert await db_session.scalar(select(func.count()).select_from(Download)) == 1
