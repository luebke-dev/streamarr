"""Administrator operations. No state transition follows a client-provided path."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from pathlib import Path
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.exc import StaleDataError

from streamarr.modules.computing.services import runners
from streamarr.modules.gaming.models.installations import GameBuild
from streamarr.modules.gaming.services import container_profiles as cp
from streamarr.modules.media.models.media import MediaItem

from . import agent, publication, queue, recipe, sessions, storage
from .contracts import Operation, Plan, Registration
from .storage import InstallError

AGENT_PHASES = {"installing", "step_review", "input_review"}
ACTIVE_PHASES = AGENT_PHASES | {"manual", "testing"}
CANCELLABLE = ACTIVE_PHASES | {
    "waiting",
    "staging",
    "copying",
    "prepared",
    "checking",
    "freezing",
    "draft",
    "tested",
    "review",
    "failed",
}
RETRYABLE = {"failed", "cancelled", "removed"}


def inbox() -> Path:
    return Path(cp.GAMES_LIBRARY_CONTAINER) / ".install-inbox"


def require(job, *phases: str) -> None:
    if job.phase not in phases:
        raise InstallError("phase_changed")


async def register(db, request: Registration, actor: UUID):
    game = await db.get(MediaItem, request.game)
    if not game or game.media_type != "GAMES":
        raise HTTPException(404, "game_not_found")
    path, manifest = await asyncio.to_thread(
        storage.inspect_package, inbox() / request.directory, None, library=inbox()
    )
    job, _ = await queue.enqueue(
        db,
        game.guid,
        title=game.title,
        path=path,
        manifest=manifest,
        source=request.source,
        product=request.product or str(game.guid),
        edition=request.edition,
        release=request.release,
        operator=actor,
    )
    await db.commit()
    return job


async def refresh(job: GameBuild):
    # Re-check files from the same receipt. An administrator may fill gaps but
    # cannot authorize reading sibling files from a common download root.
    files = job.manifest["files"]
    names = [row["path"] for row in files] if job.manifest.get("exact") else None
    _, job.manifest = await asyncio.to_thread(
        storage.inspect_package,
        Path(job.source_path),
        names,
        library=inbox() if job.manifest.get("library") else None,
    )
    job.reason = None


async def stage(db, job: GameBuild, plan: Plan, actor: UUID):
    require(job, "waiting")
    rows = storage.checked_files(job.manifest, plan.components, plan.required)
    if plan.main:
        storage.executable(rows, plan.main.executable, plan.runner)
    elif not any(
        row["kind"] == ("windows" if plan.runner == "wine" else "linux") for row in rows
    ):
        raise InstallError("archive_requires_extraction")
    if plan.agent:
        await agent.connection(db)
    image = await recipe.runtime(db, plan.runner)
    profile = await cp.platform_runner(db, plan.runner)
    if not profile:
        raise InstallError("runner_unavailable")
    node = await runners.by_id(plan.host, db)
    if "gaming" not in node.policy.roles or not node.secret:
        raise InstallError("host_unavailable")
    job.edition = plan.edition
    job.components = sorted(set(plan.components))
    job.fingerprint = queue.identity(
        job.game_guid, job.source, job.product, job.edition, job.release, job.components
    )
    job.host = plan.host
    job.operator = actor
    job.phase = "staging"
    job.plan = {**plan.model_dump(mode="json"), "image": image, "profile": profile.name}
    job.reason = None
    job.due_at = queue.now()
    queue.history(db, job, "Stage", actor)


async def start(db, job, *, automatic=False) -> None:
    require(job, "prepared")
    if job.plan.get("agent"):
        await agent.begin(db, job, automatic=automatic)
    job.due_at = queue.now() + timedelta(seconds=5)
    queue.history(db, job, "Start setup", job.operator)
    await sessions.launch(db, job, setup=True)


async def takeover(job, actor: UUID, *, reason=None) -> None:
    require(job, *ACTIVE_PHASES)
    if job.session_id:
        await sessions.status(job, takeover=True)
    job.operator = actor
    job.reason = reason
    job.plan = {**job.plan, "automatic": False}
    job.agent = {}
    job.due_at = queue.now() + timedelta(seconds=45)
    if job.phase != "testing":
        job.phase = "manual"


async def finish(job, actor: UUID):
    require(job, "manual", "installing")
    await sessions.confirm_finished(job)
    job.phase = "checking"
    job.reason = None
    job.agent = {}
    job.due_at = queue.now()
    job.evidence = {**job.evidence, "finished_by": str(actor)}


async def test(db, job, draft):
    require(job, "draft", "tested")
    await sessions.require_idle(job.host, job.attempt)
    if job.phase == "draft":
        if not draft:
            raise InstallError("draft_required")
        await asyncio.to_thread(recipe.draft_profile, job, draft)
    elif draft and draft.model_dump() != job.evidence["draft"]:
        raise InstallError("profile_changed")
    job.due_at = queue.now() + timedelta(seconds=15)
    job.reason = None
    await sessions.launch(db, job, setup=False)


async def review(db, job, op: Operation, actor: UUID) -> None:
    if op.action == "approve_input":
        require(job, "input_review")
        await agent.approve_input(db, job, op.approval)
    elif op.action == "approve_step":
        require(job, "step_review")
        await agent.checked_settings(db, job)
        await recipe.runtime(db, job.plan["runner"], job.plan["image"])
        await asyncio.to_thread(recipe.approve_step, job, op.approval)
        job.phase = "installing"
        job.due_at = queue.now() + timedelta(seconds=3)
        await db.commit()
        current = await agent.locked(db, job.guid)
        if (
            current
            and current.phase == "installing"
            and current.agent.get("pending") == op.approval
        ):
            await agent.checked_settings(db, current)
            await asyncio.to_thread(recipe.dispatch_step, current)
    elif op.action == "reject_step":
        require(job, "step_review", "input_review")
        await takeover(job, actor, reason="takeover_required")
    elif op.action == "confirm_test":
        require(job, "testing")
        await sessions.confirm_test(job)
        job.due_at = None
    else:
        require(job, "testing", "review", "tested")
        await sessions.stop(job, require_exit=False)
        job.phase = "draft"
        job.due_at = None
        job.evidence = {**job.evidence, "checks": []}
        job.reason = "test_rejected"


async def cancel(job, actor):
    require(job, *CANCELLABLE)
    await sessions.stop(job, require_exit=False)
    job.agent = {}
    job.operator = actor
    job.reason = None
    job.due_at = queue.now()
    # Do not race a copy thread. A retry gets a new immutable UUID.
    if job.phase in {"copying", "freezing"}:
        job.phase = "cancelling"
        job.due_at = queue.now() + timedelta(hours=1)
    else:
        job.phase = "discarding"


def _retry(job):
    require(job, *RETRYABLE)
    if job.session_id:
        raise InstallError("shutdown_unknown")
    if job.phase == "failed":
        job.phase = "resetting"
        job.due_at = queue.now()
        return
    reset(job)


def reset(job) -> None:
    job.fingerprint = queue.identity(
        job.game_guid, job.source, job.product, job.edition, job.release, job.components
    )
    job.attempt = uuid4()
    job.phase = "waiting"
    job.plan = {}
    job.evidence = {}
    job.profile = {}
    job.agent = {}
    job.approved_at = None
    job.reason = None
    job.due_at = None


async def _manage_version(db, job, op, actor):
    if op.action == "publish":
        require(job, "review")
        await publication.publish(db, job, actor, op.sharing)
    elif op.action == "rollback":
        require(job, "superseded")
        await publication.publish(db, job, actor, op.sharing)
    elif op.action == "sharing":
        require(job, "published", "superseded")
        publication.sharing(job, op.sharing)
        job.due_at = queue.now() if job.phase == "published" else None
        queue.history(db, job, "Access updated", actor)
    elif op.action == "uninstall":
        require(job, "published", "superseded")
        await publication.retire(db, job, actor)
    else:
        raise InstallError("unknown_operation")


async def change(db, guid: UUID, op: Operation, actor: UUID) -> GameBuild:
    # The title row is always locked before a build for switches and launches.
    if op.action in {"publish", "rollback", "uninstall"}:
        game = select(GameBuild.game_guid).filter_by(guid=guid).scalar_subquery()
        await db.scalar(
            select(MediaItem.guid).where(MediaItem.guid == game).with_for_update()
        )
    job = await agent.locked(db, guid)
    if not job:
        raise HTTPException(404, "build_not_found")
    if job.attempt != op.attempt or job.version != op.version:
        raise InstallError("phase_changed")
    if (
        op.action
        in {
            "start",
            "takeover",
            "test",
            "finish",
            "confirm_test",
            "publish",
            "rollback",
            "uninstall",
            "cancel",
            "approve_step",
            "approve_input",
            "discard",
            "sharing",
        }
        and not op.confirmed
    ):
        raise InstallError("confirm_required")
    if (
        job.session_id
        and job.operator != actor
        and op.action not in {"takeover", "cancel"}
    ):
        raise InstallError("takeover_required")
    try:
        await _apply(db, job, op, actor)
        await db.commit()
    except (IntegrityError, StaleDataError):
        await db.rollback()
        raise InstallError("conflicting_build") from None
    return job


async def _apply(db, job, op, actor):
    action = op.action
    if action == "stage" and op.plan:
        await stage(db, job, op.plan, actor)
        return
    if action == "refresh":
        require(job, "waiting")
        await refresh(job)
    elif action == "start":
        job.operator = actor
        await start(db, job)
        return
    elif action == "takeover":
        await takeover(job, actor)
    elif action == "finish":
        await finish(job, actor)
    elif action == "test":
        job.operator = actor
        await test(db, job, op.draft)
    elif action in {
        "confirm_test",
        "reject_test",
        "reject_step",
        "approve_step",
        "approve_input",
    }:
        await review(db, job, op, actor)
    elif action in {"cancel", "discard"}:
        await cancel(job, actor)
    elif action == "retry":
        _retry(job)
    elif action == "retry_cleanup":
        require(job, "cleanup_failed")
        job.phase = job.evidence["cleanup"]
        job.due_at = queue.now()
    else:
        await _manage_version(db, job, op, actor)
        return
    queue.history(db, job, action, actor)
