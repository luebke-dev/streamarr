"""Worker and scheduler lifecycle. API producers only need the task registry."""

import asyncio
import logging
import os

from prometheus_client import multiprocess
from taskiq import TaskiqEvents, TaskiqState

from streamarr.infrastructure.messaging.broker import WORKER_UP, create_scheduler
from streamarr.modules.settings.services.store import load_settings_from_database
from streamarr.runtime.registry import broker as broker

logger = logging.getLogger(__name__)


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


async def _close_pools() -> None:
    from streamarr.core.database import sessionmanager
    from streamarr.infrastructure.cache.redis_client import close_redis

    await asyncio.gather(close_redis(), sessionmanager.close())


@broker.on_event(TaskiqEvents.CLIENT_SHUTDOWN)
async def _scheduler_stopped(_state: TaskiqState) -> None:
    # Other producers share their pools with the enclosing application.
    if broker.is_scheduler_process:
        await _close_pools()


@broker.on_event(TaskiqEvents.WORKER_SHUTDOWN)
async def _worker_stopped(_state: TaskiqState) -> None:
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
    await _close_pools()
    if os.getenv("PROMETHEUS_MULTIPROC_DIR"):
        multiprocess.mark_process_dead(os.getpid())
    elif server := getattr(_state, "metrics_server", None):
        await asyncio.to_thread(server.shutdown)
        server.server_close()


scheduler = create_scheduler()
