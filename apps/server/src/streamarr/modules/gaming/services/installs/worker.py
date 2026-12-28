"""Drive a single durable installation. No unowned profiles or downloads are deleted."""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import timedelta
from threading import Event
from types import SimpleNamespace
from uuid import UUID

import httpx
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.exc import StaleDataError

from streamarr.modules.automation.services.assistant import AssistantError
from streamarr.modules.gaming.models.installations import GameBuild
from streamarr.modules.media.models.media import MediaItem

from . import (
    agent,
    archives,
    automatic,
    engines,
    manager,
    policy,
    publication,
    queue,
    sessions,
    storage,
)
from .storage import InstallError

logger = logging.getLogger(__name__)
_CLEANUP = {"discarding", "cancelling", "resetting", "removing"}
_COPY = {"staging": "copying", "checking": "freezing", "unpacking": "extracting"}


def reason(exc: Exception) -> str:
    if isinstance(exc, InstallError):
        return str(exc)
    if isinstance(exc, AssistantError):
        return "assistant_" + exc.code
    if isinstance(exc, (httpx.HTTPError, HTTPException)):
        return "host_unavailable"
    if isinstance(exc, OSError):
        return "storage_error"
    if isinstance(exc, (IntegrityError, StaleDataError)):
        return "conflicting_build"
    return "invalid_package"


def _later(job, seconds=0):
    job.due_at = queue.now() + timedelta(seconds=seconds)


async def _expand(db, snapshot):
    stopped = Event()
    task = asyncio.create_task(
        asyncio.to_thread(archives.unpack, snapshot, manager.inbox(), stopped)
    )
    try:
        while not task.done():
            done, _ = await asyncio.wait({task}, timeout=2)
            if done:
                break
            phase = await db.scalar(
                select(GameBuild.phase).filter_by(
                    guid=snapshot.guid, attempt=snapshot.attempt
                )
            )
            await db.commit()
            if phase != "extracting":
                stopped.set()
        return await task
    finally:
        stopped.set()


async def _copy(db, job):
    staging = job.phase == "staging"
    job.phase = _COPY[job.phase]
    _later(job, 6 * 3600)
    # No lock or ORM object crosses the copy. A cancelled worker cannot
    # commit another attempt's output, even if a large file is still copying.
    snapshot = SimpleNamespace(
        guid=job.guid,
        phase=job.phase,
        attempt=job.attempt,
        plan=job.plan,
        components=job.components,
        source_path=job.source_path,
        manifest=job.manifest,
        evidence=job.evidence,
        host=job.host,
    )
    await db.commit()
    if snapshot.phase == "extracting":
        result = await _expand(db, snapshot)
    elif staging:
        await engines.prepare(snapshot.plan)
        result = await asyncio.to_thread(
            storage.stage, snapshot, library=manager.inbox()
        )
        if "unpacked" in snapshot.evidence:
            await asyncio.to_thread(storage.remove_expanded, snapshot.attempt)
    else:
        await asyncio.to_thread(storage.withdraw, snapshot.attempt, setup=True)
        await sessions.require_idle(snapshot.host, snapshot.attempt)
        result = await asyncio.to_thread(storage.freeze, snapshot)
        await asyncio.to_thread(storage.remove_tree, snapshot.attempt, setup=True)
    current = await agent.locked(db, snapshot.guid)
    if not current or current.attempt != snapshot.attempt:
        return
    if current.phase == "cancelling":
        current.phase = "discarding"
        _later(current)
        return
    if current.phase != snapshot.phase:
        return
    if snapshot.phase == "extracting":
        current.evidence = {**current.evidence, "unpacked": result}
        current.phase = "waiting"
        queue.history(db, current, "Unpacked", current.operator)
        if current.plan.get("automatic"):
            _later(current)
        else:
            current.plan = {}
            current.due_at = None
            await queue.notify_review(db, current)
        return
    if "unpacked" in current.evidence:
        evidence = dict(current.evidence)
        evidence["archive"] = evidence.pop("unpacked")["archive"]
        current.evidence = evidence
    installer = staging and current.plan["method"] == "installer"
    key = "input" if installer else "version"
    current.evidence = {**current.evidence, key: result}
    current.phase = "prepared" if installer else "draft"
    current.due_at = None
    if current.plan.get("automatic"):
        if not installer and current.plan["expected_result"] != result["stamp"]:
            current.reason = "changed_package"
            current.plan = {**current.plan, "automatic": False}
        else:
            _later(current)
            return
    await queue.notify_review(db, current)


async def _cleanup(db, job):
    if job.session_id:
        raise InstallError("shutdown_unknown")
    await asyncio.to_thread(storage.remove_expanded, job.attempt)
    existing = [
        setup
        for setup in (True, False)
        if await asyncio.to_thread(storage.withdraw, job.attempt, setup=setup)
    ]
    if existing:
        await sessions.require_idle(job.host, job.attempt)
        for setup in existing:
            await asyncio.to_thread(storage.remove_tree, job.attempt, setup=setup)
    if job.phase == "resetting":
        manager.reset(job)
        return
    job.phase = "removed" if job.phase == "removing" else "cancelled"
    job.fingerprint = None
    job.reason = None
    job.due_at = None
    queue.history(
        db,
        job,
        "Installation removed" if job.phase == "removed" else "Attempt discarded",
        job.operator,
    )


async def _test(db, job, live):
    if not job.plan.get("automatic"):
        _later(job, 30)
        return
    await policy.still_authorized(db, job)
    if live["frame"] and live.get("program_ready") is True and live["age"] >= 10:
        await sessions.confirm_test(job, manual=False)
        if job.phase == "review":
            job.due_at = None
            await queue.notify_review(db, job)
        else:
            _later(job)
    elif live["age"] > 90:
        raise InstallError("test_incomplete")
    else:
        _later(job, 5)


async def _report(job):
    report = await asyncio.to_thread(storage.setup_report, job.attempt)
    state = report["state"]
    if state == "failed":
        raise InstallError("setup_failed")
    previous = job.evidence.get("work")
    sample = await asyncio.to_thread(storage.progress, job.attempt)
    if sample["bytes"] > job.plan["working_bytes"] or not await asyncio.to_thread(
        storage.free_bytes
    ):
        raise InstallError("space")
    job.evidence = {**job.evidence, "work": sample, "state": state}
    pending = job.agent.get("pending")
    if (
        pending
        and report.get("last") == pending
        and state in {"running", "finished", "verifying"}
    ):
        job.agent = {**job.agent, "pending": None, "last_change": time.time()}
    if not job.agent:
        _later(job, 30)
        return False
    if job.agent.get("pending"):
        if job.evidence["steps"][-1]["operation"]["expires"] + 300 < time.time():
            raise InstallError("uncertain_input")
        _later(job, 4)
        return False
    if state == "finished":
        await manager.finish(job, job.operator)
        return False
    # Do not transmit images while local signals indicate ongoing work.
    if state != "running" or sample.get("partial") or (previous and previous != sample):
        job.agent = {**job.agent, "last_change": time.time()}
        _later(job, 6)
        return False
    return True


async def _active(db, job):
    if time.time() >= job.evidence["deadline"]:
        raise InstallError("session_expired")
    if job.phase in {"input_review", "step_review"}:
        raise InstallError("approval_changed")
    live = await sessions.status(job)
    if not live["alive"]:
        raise InstallError("session_changed")
    if job.phase == "testing":
        await _test(db, job, live)
        return
    if job.agent:
        await agent.checked_settings(db, job)
    if await _report(job):
        await agent.observe(db, job, live)


async def _next(db, job):
    if job.plan.get("automatic") and job.phase in {"unpacking", "waiting", "staging"}:
        await policy.still_authorized(db, job)
    if job.phase == "waiting":
        if not await automatic.matching(db, job):
            job.due_at = None
            await queue.notify_review(db, job, initial=True)
    elif job.phase == "published":
        await publication.notify(db, job, await db.get(MediaItem, job.game_guid))
    elif job.phase in _COPY:
        await _copy(db, job)
    elif job.phase in _COPY.values():
        raise InstallError("work_interrupted")
    elif job.phase in _CLEANUP:
        await _cleanup(db, job)
    elif job.phase == "stopping":
        job.due_at = None
        await _interrupt(job, job.reason or "shutdown_unknown")
    elif job.phase in manager.ACTIVE_PHASES:
        await _active(db, job)
    elif job.plan.get("automatic") and job.phase in {"prepared", "draft", "tested"}:
        await policy.still_authorized(db, job)
        if job.phase == "prepared":
            await manager.start(db, job, automatic=True)
        else:
            await manager.test(db, job, automatic.approved_draft(job))
    else:
        job.due_at = None


async def _failed(db, guid, attempt, previous, failure):
    await db.rollback()
    job = await agent.locked(db, guid)
    if not job or job.attempt != attempt:
        return
    if job.phase == "cancelling" and previous in _COPY:
        job.phase = "discarding"
        _later(job)
        return
    if job.phase not in {previous, _COPY.get(previous)}:
        return  # An admin has taken over or another worker already moved on.
    if job.phase == "published":
        _later(job, 90)
        return
    job.due_at = None
    job.reason = failure
    if job.phase in _CLEANUP:
        job.evidence = {**job.evidence, "cleanup": job.phase}
        job.phase = "cleanup_failed"
    elif job.phase == "waiting" or job.phase in {"prepared", "draft", "tested"}:
        # A stale or disabled policy must not prevent a manual review.
        job.plan = {**job.plan, "automatic": False, "agent": False}
    elif job.session_id:
        await _interrupt(job, failure)
    else:
        job.phase = "failed"
    if job.evidence.get("last_failure") != [str(attempt), job.phase, failure]:
        job.evidence = {
            **job.evidence,
            "last_failure": [str(attempt), job.phase, failure],
        }
        queue.history(db, job, failure)
        await queue.notify_review(db, job)


async def _interrupt(job, failure):
    try:
        if job.agent and failure not in {
            "session_expired",
            "session_changed",
            "setup_failed",
            "space",
        }:
            await manager.takeover(job, job.operator, reason=failure)
            return
        await sessions.stop(job, require_exit=False)
    except (httpx.HTTPError, HTTPException, InstallError):
        # Keep the session ID and never copy or discard its output until its
        # supervisor confirms shutdown. Discard any outstanding model action.
        job.phase = "stopping"
        _later(job, 30)
    else:
        job.phase = "failed"
    job.agent = {}


async def work_once(db, guid: UUID | None = None) -> tuple[UUID, float] | None:
    query = select(GameBuild).where(GameBuild.due_at <= queue.now())
    if guid:
        query = query.filter_by(guid=guid)
    job = await db.scalar(
        query.order_by(GameBuild.due_at, GameBuild.guid)
        .limit(1)
        .with_for_update(skip_locked=True)
        .execution_options(populate_existing=True)
    )
    if not job:
        return None
    guid, attempt, previous = job.guid, job.attempt, job.phase
    try:
        await _next(db, job)
        await db.commit()
    except Exception as exc:
        # Don't log downloader paths, model text or installer responses.
        logger.warning(
            "Installation %s could not advance during %s (%s)",
            guid,
            previous,
            type(exc).__name__,
        )
        await _failed(db, guid, attempt, previous, reason(exc))
        await db.commit()
    # Short transitions can run in the same worker. A scheduled sweep also
    # recovers committed work when a task message never reached the broker.
    due = await db.scalar(select(GameBuild.due_at).filter_by(guid=guid))
    return guid, max(0.0, (due - queue.now()).total_seconds()) if due else 86400.0
