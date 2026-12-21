"""Metrics storage is selected at import time, so use clean interpreters."""

import asyncio
import os
import subprocess
import sys
from unittest.mock import AsyncMock

import pytest

from streamarr.infrastructure.observability.listener import serve_metrics
from streamarr.modules.libraries.jobs.library_monitor import _affected_libraries


def test_supervisor_aggregates_workers_and_removes_private_files(tmp_path):
    writer = """
from streamarr.infrastructure.observability.metrics import record_worker_task_event
from streamarr.infrastructure.messaging.broker import WORKER_UP
WORKER_UP.set(1)
record_worker_task_event('refresh', 'library', 'started')
"""
    supervisor = """
import subprocess, sys
from urllib.request import urlopen
from streamarr.runtime.worker import start_metrics

server = start_metrics()
try:
    for _ in range(2):
        subprocess.run([sys.executable, "-c", sys.argv[1]], check=True, timeout=30)
    with urlopen(f"http://127.0.0.1:{server.server_port}/metrics", timeout=5) as response:
        print(response.read().decode())
finally:
    server.shutdown()
    server.server_close()
"""
    result = subprocess.run(
        [sys.executable, "-c", supervisor, writer],
        env={**os.environ, "WORKER_METRICS_PORT": "0", "TMPDIR": str(tmp_path)},
        capture_output=True,
        text=True,
        timeout=75,
        check=True,
    )
    lines = result.stdout.splitlines()
    assert [line for line in lines if line.startswith("streamarr_worker_up ")] == [
        "streamarr_worker_up 1.0"
    ]
    assert [
        line for line in lines if line.startswith("streamarr_worker_task_events_total{")
    ] == [
        'streamarr_worker_task_events_total{category="library",status="started",task_id="refresh"} 2.0'
    ]
    assert not list(tmp_path.glob("streamarr-worker-*"))


def test_metrics_port_failure_is_nonfatal(monkeypatch):
    monkeypatch.setenv("WORKER_METRICS_PORT", "invalid")
    assert serve_metrics() is None


@pytest.mark.asyncio
async def test_worker_closes_monitor_and_subscriber_before_pools(monkeypatch):
    from taskiq import TaskiqState
    from streamarr.core import database
    from streamarr.infrastructure.cache import redis_client
    from streamarr.modules.settings.services import store as settings
    from streamarr.infrastructure.messaging.broker import _worker_stopped

    state = TaskiqState()
    monitor = state.library_monitor = asyncio.create_task(asyncio.sleep(60))
    watcher = state.transcode_monitor = asyncio.create_task(asyncio.sleep(60))
    subscriber = asyncio.create_task(asyncio.sleep(60))
    monkeypatch.setattr(settings, "_invalidator_task", subscriber)

    async def close():
        assert subscriber.cancelled() and monitor.cancelled() and watcher.cancelled()

    pools = [AsyncMock(side_effect=close), AsyncMock(side_effect=close)]
    monkeypatch.setattr(database.sessionmanager, "close", pools[0])
    monkeypatch.setattr(redis_client, "close_redis", pools[1])
    await _worker_stopped(state)
    for pool in pools:
        pool.assert_awaited_once()
    assert settings._invalidator_task is None


def test_monitor_matches_roots_and_children_but_not_sibling_prefixes(tmp_path):
    roots = {
        "movies": [str(tmp_path / "movies")],
        "archive": [str(tmp_path / "movies-old")],
    }
    changes = [(1, str(tmp_path / "movies")), (2, str(tmp_path / "movies" / "new.mp4"))]
    assert _affected_libraries(roots, changes) == {"movies"}


@pytest.mark.asyncio
async def test_one_watcher_per_worker_pool(monkeypatch):
    from types import SimpleNamespace
    from taskiq import TaskiqState
    from streamarr.modules.settings.services import store as settings
    from streamarr.modules.libraries.jobs import library_monitor
    from streamarr.infrastructure.messaging import broker as runtime

    start = AsyncMock()
    monkeypatch.setattr(settings, "start_settings_invalidator", start)
    monkeypatch.setenv("PROMETHEUS_MULTIPROC_DIR", "managed")
    monkeypatch.setattr(
        library_monitor, "monitor_library_changes", lambda: asyncio.sleep(60)
    )
    monkeypatch.setattr(
        "streamarr.modules.transcoding.tasks.watch_transcodes",
        lambda: asyncio.sleep(60),
    )
    process = SimpleNamespace(name="worker-0")
    monkeypatch.setattr("multiprocessing.current_process", lambda: process)
    first, second = TaskiqState(), TaskiqState()
    await runtime._worker_ready(first)
    watcher, recovery = first.library_monitor, first.transcode_monitor
    try:
        await runtime._worker_ready(first)
        assert first.library_monitor is watcher and first.transcode_monitor is recovery
        process.name = "worker-1"
        await runtime._worker_ready(second)
        assert not hasattr(second, "library_monitor")
        assert not hasattr(second, "transcode_monitor")
        assert start.await_count == 3
    finally:
        watcher.cancel()
        recovery.cancel()
        await asyncio.gather(watcher, recovery, return_exceptions=True)
        runtime.WORKER_UP.set(0)
