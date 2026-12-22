import json
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx

from streamarr.infrastructure.cache.redis_client import get_redis
from streamarr.infrastructure.messaging import task_events, task_progress
from streamarr.modules.admin.services import system_monitor as monitor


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
    monkeypatch.setattr(monitor, "_runner_samples", AsyncMock(return_value=[]))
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

    from streamarr.infrastructure.observability import metrics as metrics
    from streamarr.infrastructure.observability import sampler as sampler
    from streamarr.modules.downloads.models.downloader import Downloader
    from streamarr.modules.downloads.models.downloads import Download
    from streamarr.modules.media.models.media import MediaItem, MediaType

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


async def test_idle_dashboard_reads_one_cached_point_without_probing(
    client, admin_headers, user_headers, monkeypatch
):
    probes = AsyncMock(side_effect=AssertionError("no per-viewer probing"))
    monkeypatch.setattr(monitor, "_runner_samples", probes)
    monkeypatch.setattr(monitor, "_worker", probes)
    url = "/api/system/monitor?latest=true"
    assert (await client.get(url, headers=user_headers)).status_code == 403
    assert (await client.get(url, headers=admin_headers)).json()["history"] == []
    redis = await get_redis()
    now = time.time()
    point = {"at": now, "hosts": [{"id": "default", "status": "ok", "gpus": []}]}
    await redis.lpush(monitor._HISTORY, json.dumps({"at": 1}), json.dumps(point))
    response = await client.get(url, headers=admin_headers)
    assert "no-store" in response.headers["cache-control"]
    assert response.json()["history"] == [point]
    probes.assert_not_awaited()


async def test_host_metrics_isolate_legacy_unreachable_and_duplicate_hosts(monkeypatch):
    from streamarr.modules.computing.services.runners import Host, Policy

    hosts = [
        Host(
            Policy(id=letter * 32, name="Lab" if letter in "ab" else ""),
            f"https://{letter}.invalid",
            "secret",
        )
        for letter in "abcd"
    ]
    monkeypatch.setattr(monitor.runners, "hosts", AsyncMock(return_value=hosts))
    calls = []

    def request(req):
        assert req.url.path == "/api/gpu-samples" and req.url.params["system"] == "true"
        assert req.headers["authorization"].startswith("Bearer ")
        calls.append(req.url.host)
        if req.url.host == "b.invalid":
            raise httpx.ReadTimeout("runner timeout")
        if req.url.host == "d.invalid":
            return httpx.Response(200, json={"gpus": None})
        if req.url.host == "c.invalid":
            return httpx.Response(200, json=[{"name": "old", "busy": True}, None])
        return httpx.Response(
            200,
            json={
                "hostname": "not the alias",
                "gpus": [
                    {
                        "name": "Card",
                        "id": "a" * 16,
                        "busy": 0,
                        "total": 42,
                        "used": 2,
                        "path": "hidden",
                    },
                    {"name": "Card", "id": "not-a-public-id", "busy": 200, "used": -1},
                ],
                "counters": {
                    "ram_used": 64,
                    "ram_total": 128,
                    "private": "do-not-export",
                },
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(request)) as client:
        monkeypatch.setattr(
            monitor, "get_pinned_async_client", AsyncMock(return_value=client)
        )
        main, offline, old, bad = await monitor._runner_samples()
    assert sorted(calls) == [f"{letter}.invalid" for letter in "abcd"]
    assert main["name"] != offline["name"] and main["name"].startswith("Lab")
    assert main["status"] == "ok" and main["ram_used"] == 64
    assert main["gpus"][0] == {
        "name": "Card",
        "id": "a" * 16,
        "busy": 0,
        "used": 2,
        "total": 42,
    }
    assert main["gpus"][1] == {
        "name": "Card",
        "busy": None,
        "used": None,
        "total": None,
    }
    assert old["status"] == "gpu_only" and old["gpus"][0]["busy"] is None
    assert offline["status"] == bad["status"] == "unavailable"
    assert not any(
        v in json.dumps([main, offline, old, bad])
        for v in ("secret", "hidden", ".invalid", "do-not-export")
    )


async def test_host_rates_follow_identity_and_reset_after_gaps_or_restarts(monkeypatch):
    redis = await get_redis()

    def sample(ident, node, count, idle, tx):
        return {
            "id": ident,
            "status": "ok",
            "name": ident,
            "node": node,
            "ticks": count,
            "idle": idle,
            "tx": tx,
            "gpus": [],
        }

    first = sample("a", "first-instance", 100, 40, 1000)
    second = sample("b", "other-instance", 500, 300, 2400)

    async def record(at, hosts):
        monkeypatch.setattr(
            monitor, "local_sample", lambda: {"at": at, "ticks": at, "gpus": []}
        )
        monkeypatch.setattr(monitor, "_runner_samples", AsyncMock(return_value=hosts))
        await monitor.sample_resources(redis, {}, [], 10)
        result = await monitor.latest_point()
        assert all(
            k not in json.dumps(result)
            for k in ('"node"', '"idle"', '"ticks"', "instance", '"tx"')
        )
        return result["hosts"]

    assert "cpu" not in (await record(100, [first, second]))[0]
    b, a = await record(
        110,
        [
            sample("b", "other-instance", 600, 300, 2700),
            sample("a", "first-instance", 200, 110, 1100),
        ],
    )
    assert (a["cpu"], a["tx_bps"]) == (30, 10)
    assert (b["cpu"], b["tx_bps"]) == (100, 30)
    a, b = await record(
        120,
        [
            sample("a", "new-instance", 300, 130, 1300),
            {"id": "b", "name": "b", "gpus": [], "status": "unavailable"},
        ],
    )
    assert "cpu" not in a and "tx_bps" not in a and "cpu" not in b
    (b,) = await record(130, [sample("b", "other-instance", 800, 350, 3300)])
    assert "cpu" not in b and "tx_bps" not in b
    (b,) = await record(200, [sample("b", "other-instance", 900, 400, 3500)])
    assert "cpu" not in b and "tx_bps" not in b
