"""Activity-log helpers for background task status events."""

from __future__ import annotations

import json
import logging
import uuid
from typing import Any

from taskiq.abc.middleware import TaskiqMiddleware

from streamarr.core.database import sessionmanager
from streamarr.infrastructure.messaging.task_progress import finish_run, start_run
from streamarr.infrastructure.observability.metrics import (
    record_worker_task_event as record_task_metric,
)
from streamarr.modules.admin.schemas.activity_log import ActivityLogCreate
from streamarr.modules.admin.services.activity_log import ActivityLogService

logger = logging.getLogger(__name__)


def _message_labels(message: Any) -> dict:
    labels = getattr(message, "labels", None)
    return labels if isinstance(labels, dict) else {}


def _message_task_id(message: Any, labels: dict) -> str:
    task_name = getattr(message, "task_name", None)
    raw_task_id = labels.get("streamarr_task_id") or labels.get("task_id") or task_name
    return str(raw_task_id or "unknown")


def _message_category(task_id: str, labels: dict) -> str:
    raw_category = labels.get("streamarr_category") or labels.get("category")
    if raw_category:
        return str(raw_category)
    task_id_lower = task_id.lower()
    if "download" in task_id_lower:
        return "downloads"
    if any(token in task_id_lower for token in ("metadata", "trending", "rating")):
        return "metadata"
    if "library" in task_id_lower and "scan" in task_id_lower:
        return "library"
    if any(token in task_id_lower for token in ("cleanup", "storage")):
        return "cleanup"
    if any(token in task_id_lower for token in ("recommendation", "similarity")):
        return "recommendations"
    if "reindex" in task_id_lower:
        return "search"
    return "worker"


def _message_run_id(message: Any, labels: dict) -> str:
    run_id = labels.get("streamarr_run_id") or labels.get("run_id")
    if not run_id:
        run_id = getattr(message, "task_id", None)
    if run_id:
        return str(run_id)
    run_id = str(uuid.uuid4())
    try:
        labels["streamarr_run_id"] = run_id
        if hasattr(message, "labels"):
            message.labels = labels
    except Exception as exc:
        logger.debug("Could not attach task labels (%s)", type(exc).__name__)
    return run_id


def _result_error(result: Any) -> str | None:
    is_error = bool(getattr(result, "is_err", False))
    if not is_error:
        return None
    error = getattr(result, "error", None)
    return str(error or "Task failed")


class WorkerTaskEventMiddleware(TaskiqMiddleware):
    """Record Taskiq lifecycle callbacks in the activity log."""

    async def pre_send(self, message):
        labels = _message_labels(message)
        task_id = _message_task_id(message, labels)
        category = _message_category(task_id, labels)
        run_id = _message_run_id(message, labels)
        await record_worker_task_event(
            task_id=task_id,
            category=category,
            status="queued",
            run_id=run_id,
            message=f"Queued worker task {task_id}",
            actor_guid=labels.get("streamarr_actor_guid"),
        )
        return message

    async def pre_execute(self, message):
        labels = _message_labels(message)
        task_id = _message_task_id(message, labels)
        await start_run(
            _message_run_id(message, labels),
            task_id,
            _message_category(task_id, labels),
        )
        return message

    async def post_execute(self, message, result) -> None:
        labels = _message_labels(message)
        task_id = _message_task_id(message, labels)
        category = _message_category(task_id, labels)
        run_id = _message_run_id(message, labels)
        error = _result_error(result)
        summary = await finish_run(run_id)
        status = (
            "failed"
            if error
            else "cancelled"
            if summary.get("cancelled")
            else "completed"
        )
        await record_worker_task_event(
            task_id=task_id,
            category=category,
            status=status,
            run_id=run_id,
            message=f"{status.title()} worker task {task_id}",
            error=error,
            duration_seconds=summary.get("duration_seconds"),
            actor_guid=labels.get("streamarr_actor_guid"),
        )


async def record_worker_task_event(
    *,
    task_id: str,
    category: str,
    status: str,
    message: str,
    run_id: str | None = None,
    error: str | None = None,
    duration_seconds: float | None = None,
    actor_guid: str | None = None,
) -> str:
    """Record a worker task event and return the run id used."""
    if status not in {"queued", "completed", "failed", "cancelled"}:
        raise ValueError(f"Unsupported task status: {status}")

    run_id = run_id or str(uuid.uuid4())
    extra_data = {
        "task_id": task_id,
        "category": category,
        "run_id": run_id,
        "status": status,
    }
    if duration_seconds is not None:
        extra_data["duration_seconds"] = round(duration_seconds, 2)
    if error:
        extra_data["error"] = error

    record_task_metric(task_id=task_id, category=category, status=status)

    try:
        async with sessionmanager.session() as db:
            await ActivityLogService(db).create(
                ActivityLogCreate(
                    event_type=f"task.{status}",
                    message=message,
                    severity="error" if status == "failed" else "info",
                    entity_type="task",
                    extra_data=json.dumps(extra_data, sort_keys=True),
                ),
                actor_guid=actor_guid,
            )
    except Exception:
        logger.warning("Failed to record worker task event", exc_info=True)

    return run_id
