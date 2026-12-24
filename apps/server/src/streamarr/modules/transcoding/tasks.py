import asyncio
import logging

from streamarr.core.database import sessionmanager
from streamarr.infrastructure.cache.redis_client import get_redis
from streamarr.infrastructure.messaging.broker import broker
from streamarr.infrastructure.messaging.tick_lock import tick_lock
from streamarr.modules.transcoding.jobs.playback import TranscodeMonitorWorker
from streamarr.modules.transcoding.services.transcoding_session import (
    REDIS_SESSIONS_SET,
)

logger = logging.getLogger(__name__)


@broker.task(
    task_name="streamarr.worker:cleanup_orphaned_transcode_containers",
    schedule=[{"cron": "*/5 * * * *"}],
)  # Every 5 minutes
async def cleanup_orphaned_transcode_containers() -> dict:
    """Keep the original broker name for scheduled jobs across upgrades."""
    from streamarr.modules.computing.services.computing import ComputingService
    from streamarr.modules.transcoding.services.transcoding_session import (
        get_transcoding_session_service,
    )

    async with sessionmanager.session() as db, ComputingService(db) as compute:
        return await _stop_orphans(compute, get_transcoding_session_service())


async def _stop_orphans(compute, sessions) -> dict:
    """Stop abandoned HLS jobs. Sprites also run during direct playback."""
    from streamarr.modules.storage.services.storage_cleanup import (
        cleanup_session_temp_files,
    )

    stopped = errors = 0
    # Sample jobs first. A runner records a job before Python receives the
    # launch response (up to 120s) and publishes its owner to Redis.
    jobs = [
        job
        for job in await compute.list_tasks({"transcode.type": "hls"})
        if job.get("status") in ("running", "pending")
        and job.get("age_seconds", 0) >= 180
    ]
    if jobs:
        active = {
            s.session_id for s in await sessions.get_all_sessions(active_only=True)
        }
        for job in jobs:
            sid = job["labels"].get("transcode.session_id")
            if not sid or sid in active:
                continue
            try:
                # A session may have been recorded while listing the other hosts.
                current = await sessions.get_session(sid)
                if current is not None and current.is_active:
                    continue
                await compute.terminate_task(job["task_id"])
                stopped += 1
                await asyncio.to_thread(cleanup_session_temp_files, sid)
            except Exception as exc:
                logger.warning(
                    "Cannot stop orphaned job %s (%s)",
                    job["task_id"],
                    type(exc).__name__,
                )
                errors += 1
    return {"stopped": stopped, "errors": errors}


@broker.task(
    task_name="streamarr.worker:cleanup_stale_transcoding_sessions",
    schedule=[{"cron": "*/15 * * * *"}],
)  # Every 15 minutes
async def cleanup_stale_transcoding_sessions() -> dict:
    """
    Clean up stale transcoding sessions from Redis.

    This task runs periodically to remove sessions whose containers
    are no longer running and haven't been accessed recently.

    Runs every 15 minutes rather than every 6 hours: a session that is still
    marked active after its container is gone consumes a slot against
    ``transcoding.max_concurrent_transcodes``, and while it does the server
    refuses new playback. Waiting 6 hours for the sweep is a 6-hour outage;
    the task itself is a container listing plus a handful of Redis writes.
    """
    from streamarr.modules.transcoding.services.transcoding_session import (
        get_transcoding_session_service,
    )

    logger.info("Starting cleanup of stale transcoding sessions")

    try:
        session_service = get_transcoding_session_service()
        cleaned_count = await session_service.cleanup_stale_sessions()

        logger.info("Cleaned up %s stale transcoding sessions", cleaned_count)

        return {
            "cleaned_sessions": cleaned_count,
        }

    except Exception as e:
        logger.error("Session cleanup failed: %s", e, exc_info=True)
        raise


MAX_TRANSCODE_RETRIES = 2
_MONITOR_PERIOD = 2


async def watch_transcodes() -> None:
    """Check owners before the next six-second segment is due.

    Like the library watcher, this runs in worker slot zero. Idle installations
    only read the Redis set size. A lease also covers multiple worker replicas.
    No activity-log rows, job results or broker messages for every poll.
    """
    while True:
        try:
            redis = await get_redis()
            if await redis.scard(REDIS_SESSIONS_SET):
                # A Docker pull may take minutes. Keep renewing while alive, but
                # allow another worker to take over promptly after a hard stop.
                async with tick_lock(
                    "streamarr:transcodes:watch", ttl=6, client=redis, renew=True
                ) as acquired:
                    if acquired:
                        await monitor_active_transcodes()
                        # Coalesce staggered polls from other worker pools.
                        await asyncio.sleep(_MONITOR_PERIOD)
                        continue
        except Exception as exc:
            logger.warning("Transcode watcher unavailable: %s", type(exc).__name__)
        await asyncio.sleep(_MONITOR_PERIOD)


@broker.task(task_name="streamarr.worker:monitor_active_transcodes")
async def monitor_active_transcodes() -> dict:
    """
    Monitor active transcoding sessions and recover from FFmpeg crashes.

    For each active session:
    - Check the owning Coordinator host for a running job
    - If crashed: attempt restart (up to MAX_TRANSCODE_RETRIES)
    - If retries exhausted: mark session as failed and notify user via WebSocket
    """
    return await TranscodeMonitorWorker(
        MAX_TRANSCODE_RETRIES
    ).monitor_active_transcodes()
