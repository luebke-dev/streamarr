import logging

from streamarr.core.database import sessionmanager
from streamarr.core.environment import direct_play_only
from streamarr.infrastructure.messaging.broker import broker
from streamarr.modules.transcoding.jobs.playback import TranscodeMonitorWorker

# Unified media models

logger = logging.getLogger(__name__)


@broker.task(
    task_name="streamarr.worker:cleanup_orphaned_transcode_containers",
    schedule=[{"cron": "*/5 * * * *"}],
)  # Every 5 minutes
async def cleanup_orphaned_transcode_containers() -> dict:
    """
    Stop and remove transcode containers that have no matching active Redis session.

    Containers can become orphaned when:
    - The Redis session expires (2h TTL) but the container keeps running
    - The frontend doesn't call stop_stream (e.g. tab closed, navigation)
    - A new transcode starts but the old one isn't stopped
    """
    from streamarr.modules.transcoding.services.transcoding_session import (
        get_transcoding_session_service,
    )

    if direct_play_only():
        return {"stopped": 0, "errors": 0}
    logger.info("Checking for orphaned transcode containers")

    try:
        session_service = get_transcoding_session_service()
        active_sessions = await session_service.get_all_sessions(active_only=True)
        active_session_ids = {s.session_id for s in active_sessions}

        stopped = 0
        errors = 0

        async with sessionmanager.session() as db:
            from streamarr.modules.computing.services.computing import ComputingService

            async with ComputingService(db) as computing_service:
                all_tasks = await computing_service.list_tasks()

                for task in all_tasks:
                    if task.get("status") not in ("running", "pending"):
                        continue

                    labels = task.get("labels", {})
                    session_id = labels.get("transcode.session_id") or labels.get(
                        "trickplay.session_id"
                    )
                    if not session_id or session_id not in active_session_ids:
                        task_id = task["task_id"]
                        logger.warning(
                            "Stopping orphaned container %s (session_id=%s)",
                            task_id,
                            session_id,
                        )
                        try:
                            await computing_service.stop_task(task_id, force=True)
                            await computing_service.delete_task(task_id)
                            if session_id:
                                from streamarr.modules.storage.services.storage_cleanup import (
                                    cleanup_session_temp_files,
                                )

                                temp_result = cleanup_session_temp_files(session_id)
                                if temp_result["deleted"]:
                                    logger.info(
                                        "Cleaned up %d temp files for orphaned session %s",
                                        temp_result["deleted"],
                                        session_id,
                                    )
                            stopped += 1
                        except Exception as e:
                            logger.error(
                                "Failed to stop orphaned container %s: %s", task_id, e
                            )
                            errors += 1

        result = {"stopped": stopped, "errors": errors}
        if stopped or errors:
            logger.info("Orphaned container cleanup: %s", result)
        return result

    except Exception as e:
        logger.error("Orphaned container cleanup failed: %s", e, exc_info=True)
        raise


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


@broker.task(
    task_name="streamarr.worker:monitor_active_transcodes",
    schedule=[{"cron": "* * * * *"}],
)  # Every minute
async def monitor_active_transcodes() -> dict:
    """
    Monitor active transcoding sessions and recover from FFmpeg crashes.

    For each active session:
    - Check if the container is still running
    - If crashed: attempt restart (up to MAX_TRANSCODE_RETRIES)
    - If retries exhausted: mark session as failed and notify user via WebSocket
    """
    return await TranscodeMonitorWorker(
        MAX_TRANSCODE_RETRIES
    ).monitor_active_transcodes()
