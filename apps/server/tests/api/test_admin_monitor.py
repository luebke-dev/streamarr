from types import SimpleNamespace
from unittest.mock import AsyncMock

from streamarr.modules.admin.services import system_monitor as monitor
from streamarr.infrastructure.messaging import task_events, task_progress
from streamarr.infrastructure.cache.redis_client import get_redis


def test_counters(tmp_path):
    proc = tmp_path / "proc"
    (proc / "net").mkdir(parents=True)
    (proc / "meminfo").write_text("MemTotal: 1024 kB\nMemAvailable: 256 kB\n")
    (proc / "stat").write_text("cpu  50 0 0 150 0 0 0 0")
    (proc / "net/dev").write_text(
        "lo: 60 0 0 0 0 0 0 0 30\neth0: 300 0 0 0 0 0 0 0 120"
    )
    card = tmp_path / "sys/class/drm/card1/device"
    card.mkdir(parents=True)
    (card / "gpu_busy_percent").write_text("32")
    data = monitor.local_sample(tmp_path)
    assert data["ram_used"] == 768 * 1024
    assert data["gpus"] == []  # sysfs on the API is unrelated to runner device grants
    monitor.rates(
        data, {"at": data["at"] - 2, "ticks": 100, "idle": 100, "rx": 100, "tx": 200}
    )
    assert data["cpu"] == 50 and data["rx_bps"] == 100 and "tx_bps" not in data


async def test_protected_snapshot(client, user_headers, admin_headers, monkeypatch):
    assert (
        await client.get("/api/system/monitor", headers=user_headers)
    ).status_code == 403
    from streamarr.infrastructure.observability import readiness

    for name in ("check_database", "check_elasticsearch", "check_redis"):
        monkeypatch.setattr(readiness, name, AsyncMock(return_value=True))
    monkeypatch.setattr(monitor, "_worker", AsyncMock(side_effect=TimeoutError()))
    monkeypatch.setattr(monitor, "gaming_ready", AsyncMock(return_value=True))
    monkeypatch.setattr(monitor, "_gpu_samples", AsyncMock(return_value=[]))
    redis = await get_redis()
    await monitor.sample_resources(
        redis, {"cache": {"used": 2, "total": 8}}, [{"name": "demo", "ok": True}], 30
    )
    res = await client.get("/api/system/monitor", headers=admin_headers)
    assert res.status_code == 200
    data = res.json()
    assert data["checks"]["database"] and not data["checks"]["worker"]
    assert data["downloaders"][0]["ok"]
    assert data["history"][0]["storage"]["cache"]["used"] == 2
    assert "node" not in data["history"][0]


async def test_cooperative_stop(client, admin_headers, user_headers, monkeypatch):
    record = AsyncMock()
    monkeypatch.setattr(task_events, "record_worker_task_event", record)
    middleware = task_events.WorkerTaskEventMiddleware()
    msg = SimpleNamespace(
        task_name="scan_media_libraries", task_id="test-run", labels={}
    )
    await middleware.pre_execute(msg)
    try:
        assert not await task_progress.checkpoint(2, 5)
        url = "/api/tasks/running"
        assert (await client.get(url, headers=user_headers)).status_code == 403
        rows = (await client.get(url, headers=admin_headers)).json()
        assert rows[0]["done"] == 2 and rows[0]["total"] == 5
        target = url + "/test-run/stop"
        assert (await client.post(target, headers=user_headers)).status_code == 403
        assert (await client.post(target, headers=admin_headers)).status_code == 200
        assert await task_progress.checkpoint(3, 5)
    finally:
        await middleware.post_execute(msg, SimpleNamespace(is_err=False))
    assert record.await_args.kwargs["status"] == "cancelled"
    assert record.await_args.kwargs["duration_seconds"] >= 0
    assert not await task_progress.list_runs()
    assert (await client.post(target, headers=admin_headers)).status_code == 409


async def test_unsupported_stop():
    await task_progress.start_run("t", "refresh_downloads", "downloads")
    try:
        assert not await task_progress.request_stop("t", "admin")
        assert not await task_progress.checkpoint(0)
    finally:
        await task_progress.finish_run("t")


async def test_inventory_sampling_aggregates_status_and_artwork(
    db_session, monkeypatch
):
    from contextlib import asynccontextmanager
    from uuid import uuid4

    from streamarr.modules.downloads.models.downloader import Downloader
    from streamarr.modules.downloads.models.downloads import Download
    from streamarr.modules.media.models.media import MediaItem, MediaType
    from streamarr.infrastructure.observability import sampler as sampler
    from streamarr.infrastructure.observability import metrics as metrics

    client = Downloader(guid=uuid4(), type="nzb", label="Test", host="localhost")
    db_session.add(client)
    await db_session.flush()
    for status, progress in [
        ("downloading", 0),
        ("downloading", 30),
        ("DOWNLOADING", 90),
        ("downloading", None),
    ]:
        db_session.add(
            Download(
                guid=uuid4(),
                title="Demo",
                type="movie",
                downloader_id=client.guid,
                status=status,
                progress=progress,
            )
        )
    db_session.add(
        MediaItem(title="Demo", media_type=MediaType.MOVIES, poster_path="poster.jpg")
    )
    await db_session.flush()

    @asynccontextmanager
    async def session():
        yield db_session

    monkeypatch.setattr(sampler.sessionmanager, "session", session)
    monkeypatch.setattr(sampler, "_sample_service_health", AsyncMock())
    monkeypatch.setattr(sampler, "_sample_downloader_clients", AsyncMock())
    monkeypatch.setattr(sampler, "_sample_storage", lambda: {})
    await sampler.sample_inventory_metrics()

    def samples(gauge):
        return [
            (s.labels, s.value) for series in gauge.collect() for s in series.samples
        ]

    assert samples(metrics.DOWNLOAD_PROGRESS_PERCENT) == [
        ({"status": "downloading"}, 40)
    ]
    [(labels, count)] = samples(metrics.DOWNLOADS)
    assert (
        count == 4
        and labels["media_type"] == "movie"
        and labels["downloader_type"] == "nzb"
    )
    [(labels, count)] = samples(metrics.MEDIA_MISSING_ARTWORK)
    assert count == 1 and labels["artwork_type"] == "backdrop"

    await db_session.rollback()
    await sampler.sample_inventory_metrics()
    assert not samples(metrics.DOWNLOADS)
    assert not samples(metrics.DOWNLOAD_PROGRESS_PERCENT)
    assert not samples(metrics.MEDIA_MISSING_ARTWORK)


async def test_playback_snapshot_selects_only_fresh_public_counters(monkeypatch):
    import json
    import time
    from unittest.mock import AsyncMock

    from streamarr.modules.admin.services import system_monitor

    redis = AsyncMock()
    monkeypatch.setattr(system_monitor, "get_redis", AsyncMock(return_value=redis))
    sample = {
        "at": time.time(),
        "tx_bps": 50,
        "gpus": [{"name": "GPU", "busy": 0}],
        "storage": {"private": 1},
    }
    redis.lindex.return_value = json.dumps(sample)
    assert await system_monitor.playback_resources() == {
        k: v for k, v in sample.items() if k != "storage"
    }
    redis.lindex.return_value = json.dumps({**sample, "at": 1})
    assert await system_monitor.playback_resources() is None
