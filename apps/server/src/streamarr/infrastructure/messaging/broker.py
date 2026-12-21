"""Taskiq runtime wiring shared by worker task modules."""

import asyncio
import logging
import os

from prometheus_client import Gauge, multiprocess
from taskiq import TaskiqEvents, TaskiqScheduler, TaskiqState
from taskiq.middlewares import SimpleRetryMiddleware
from taskiq.schedule_sources import LabelScheduleSource
from taskiq_redis import RedisAsyncResultBackend, RedisStreamBroker

from streamarr.core.config import (
    connection_settings,
    load_settings_from_database,
    settings,
)
from streamarr.core.logging import setup_logging
from streamarr.infrastructure.messaging.task_events import WorkerTaskEventMiddleware

logger = logging.getLogger(__name__)

WORKER_UP = Gauge(
    "streamarr_worker_up",
    "1 while at least one Taskiq worker is ready.",
    multiprocess_mode="livemax",
)

setup_logging(
    level=connection_settings.log_level,
    fmt=connection_settings.log_format,
)

# Ephemeral by design: nothing in the codebase reads a task result back
# (every dispatch is fire-and-forget, there is no wait_result/get_result
# anywhere), so results only need to survive long enough for the worker's
# event middleware to record success/failure. Taskiq's defaults are the
# opposite of that: ``keep_results=True`` with no expiry, which calls
# ``redis.set`` without ``ex`` and leaks one permanent key per task forever.
# That had grown to ~5M keys / 1.3 GB RAM and was the top memory consumer on
# the host, contributing to cgroup OOM kills of Redis.
#
# One hour is generous for the middleware and for a human debugging a recent
# failure; anything longer just re-accumulates. Override with
# ``WORKER_RESULT_TTL_SECONDS`` when debugging, and set it to 0 to keep
# results indefinitely (the old, leaky behaviour).
_RESULT_TTL_SECONDS = int(os.getenv("WORKER_RESULT_TTL_SECONDS", "3600"))


def build_result_backend(redis_url: str, ttl_seconds: int = _RESULT_TTL_SECONDS):
    """Create the result backend with a bounded result lifetime.

    Kept as a function so the TTL wiring is testable without re-importing this
    module (which would re-register the Prometheus gauge and raise
    ``Duplicated timeseries``).
    """
    return RedisAsyncResultBackend(
        redis_url=redis_url,
        # ``0``/negative disables the expiry again, so fall back to no TTL only
        # when explicitly requested.
        result_ex_time=ttl_seconds if ttl_seconds > 0 else None,
    )


result_backend = build_result_backend(settings.redis_url)

# The task stream is unbounded by default: every cron tick is appended and
# nothing ever removes an acknowledged entry, so the key grows without limit
# (it had reached ~138k entries before this cap was added). ``maxlen`` makes
# Redis trim on write. The bound is generous enough to hold a scan's fan-out
# of per-file probe/index tasks while a slow consumer catches up.
_STREAM_MAXLEN = 50_000

broker = (
    RedisStreamBroker(url=settings.redis_url, maxlen=_STREAM_MAXLEN)
    .with_result_backend(result_backend)
    .with_middlewares(
        WorkerTaskEventMiddleware(),
        SimpleRetryMiddleware(default_retry_count=3),
    )
)


@broker.on_event(TaskiqEvents.WORKER_STARTUP, TaskiqEvents.CLIENT_STARTUP)
async def _hydrate_settings_from_database(_state: TaskiqState) -> None:
    """Populate the global ``settings`` snapshot from the database.

    The FastAPI app hydrates ``settings`` in its lifespan, but the Taskiq
    worker and scheduler processes never run that code path. Without this
    hook they would only ever see the in-memory defaults (email/transcoding/
    oidc disabled, empty API keys, …) and admin changes stored in the DB
    would be invisible to background jobs. ``WORKER_STARTUP`` fires for the
    worker process and ``CLIENT_STARTUP`` for the scheduler process.
    """
    try:
        await load_settings_from_database()
    except Exception:
        logger.error("Failed to load settings from database", exc_info=True)


@broker.on_event(TaskiqEvents.WORKER_STARTUP)
async def _worker_ready(_state: TaskiqState) -> None:
    from multiprocessing import current_process

    from streamarr.modules.libraries.jobs.library_monitor import monitor_library_changes
    from streamarr.modules.settings.services.store import start_settings_invalidator
    from streamarr.modules.transcoding.tasks import watch_transcodes

    await start_settings_invalidator()
    WORKER_UP.set(1)
    # Taskiq preserves slot names across restarts. One watcher per pool.
    if current_process().name not in ("MainProcess", "worker-0"):
        return
    for name, run in (
        ("library_monitor", monitor_library_changes),
        ("transcode_monitor", watch_transcodes),
    ):
        monitor = getattr(_state, name, None)
        if monitor is None or monitor.done():
            setattr(_state, name, asyncio.create_task(run(), name=name))

    # Preserve the endpoint for direct, single-process Taskiq invocations.
    if os.getenv("PROMETHEUS_MULTIPROC_DIR") or getattr(_state, "metrics_server", None):
        return
    from streamarr.infrastructure.observability.listener import serve_metrics

    _state.metrics_server = serve_metrics()


@broker.on_event(TaskiqEvents.WORKER_SHUTDOWN)
async def _worker_stopped(_state: TaskiqState) -> None:
    from streamarr.core.database import sessionmanager
    from streamarr.infrastructure.cache.redis_client import close_redis
    from streamarr.modules.settings.services.store import stop_settings_invalidator

    WORKER_UP.set(0)
    watchers = [
        task
        for name in ("library_monitor", "transcode_monitor")
        if (task := getattr(_state, name, None)) is not None
    ]
    for task in watchers:
        task.cancel()
    await asyncio.gather(*watchers, return_exceptions=True)
    await stop_settings_invalidator()
    await asyncio.gather(close_redis(), sessionmanager.close())
    if os.getenv("PROMETHEUS_MULTIPROC_DIR"):
        multiprocess.mark_process_dead(os.getpid())
    elif server := getattr(_state, "metrics_server", None):
        await asyncio.to_thread(server.shutdown)
        server.server_close()


def create_scheduler():
    return TaskiqScheduler(broker=broker, sources=[LabelScheduleSource(broker)])
