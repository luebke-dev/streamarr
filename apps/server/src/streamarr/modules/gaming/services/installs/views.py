"""Serialize explicit build fields. Player views omit all installation material."""

from __future__ import annotations

import asyncio
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import load_only

from streamarr.integrations.launchers.managed import destination
from streamarr.modules.automation.services import assistant
from streamarr.modules.computing.services import runners
from streamarr.modules.gaming.models.installations import GameBuild
from streamarr.modules.gaming.services import container_profiles as cp
from streamarr.modules.media.models.media import MediaItem
from streamarr.modules.media.services.media_access import get_visible_media_item
from streamarr.modules.users.models.user import User

from . import access, agent, archives, engines, manager, policy, storage
from .contracts import Plan
from .storage import InstallError


def summary(job: GameBuild) -> dict:
    return {
        "id": job.guid,
        "game": job.game_guid,
        "title": job.source_title,
        "source": job.source,
        "product": job.product,
        "edition": job.edition,
        "release": job.release,
        "attempt": job.attempt,
        "phase": job.phase,
        "reason": job.reason,
        "version": job.version,
        "host": job.host,
        "updated": job.updated_at,
    }


async def list_jobs(db, *, game: UUID | None, active: bool, offset: int, limit: int):
    query = select(GameBuild, MediaItem.title).join(
        MediaItem, GameBuild.game_guid == MediaItem.guid
    )
    if game:
        query = query.filter(GameBuild.game_guid == game)
    if active:
        query = query.filter(
            GameBuild.phase.notin_(["published", "cancelled", "removed", "superseded"])
        )
    # The file inventory may cover tens of thousands of files.
    query = query.options(
        load_only(
            GameBuild.guid,
            GameBuild.game_guid,
            GameBuild.source,
            GameBuild.product,
            GameBuild.edition,
            GameBuild.release,
            GameBuild.source_title,
            GameBuild.attempt,
            GameBuild.phase,
            GameBuild.reason,
            GameBuild.version,
            GameBuild.host,
            GameBuild.updated_at,
        )
    )
    rows = (
        await db.execute(
            query.order_by(GameBuild.updated_at.desc(), GameBuild.guid)
            .offset(offset)
            .limit(limit + 1)
        )
    ).all()
    return {
        "items": [{**summary(job), "game_title": title} for job, title in rows[:limit]],
        "more": len(rows) > limit,
    }


async def options(db):
    nodes = await runners.hosts(db)
    hosts = [
        {"id": node.id, "name": node.policy.name or node.id}
        for node in nodes
        if engines.compatible(node, "linux")
    ]
    settings = assistant.connection(
        await assistant.get_settings(db)
    ).config.installation
    users = (
        await db.execute(
            select(User.guid, User.first_name, User.last_name, User.preferred_username)
            .where(User.is_active.is_(True))
            .order_by(User.first_name, User.last_name)
        )
    ).all()
    return {
        "runners": await engines.choices(db, nodes),
        "hosts": hosts,
        "suggestions": settings.enabled,
        "agent": settings.enabled,
        "automatic": settings.enabled and settings.automatic,
        "players": [
            {"id": uid, "name": username or f"{first} {last}".strip() or str(uid)}
            for uid, first, last, username in users
        ],
    }


async def find(db, guid: UUID, *, lock=False):
    job = (
        await agent.locked(db, guid)
        if lock
        else await db.get(GameBuild, guid, populate_existing=True)
    )
    if not job:
        raise HTTPException(404, "build_not_found")
    return job


def files(job, section: str):
    if section == "package":
        if job.evidence.get("archive") and job.plan.get("method") == "portable":
            return job.evidence["version"]["files"]
        return job.evidence.get("input", storage.receipt(job))["files"]
    return job.evidence.get("version", {}).get("files", [])


def file_info(rows: list[dict]) -> dict:
    return {
        "count": len(rows),
        "bytes": sum(r["size"] for r in rows),
        "missing": [
            r["path"] for r in rows if r["kind"] == "missing" and not r["optional"]
        ][:10],
        "components": [r["path"] for r in rows if r["optional"]][:500],
        "programs": [
            {"path": r["path"], "kind": r["kind"]}
            for r in rows
            if r["kind"] in {"linux", "windows"}
        ][:300],
    }


async def detail(db, job, actor: UUID) -> dict:
    saved = await policy.rule(db, job.game_guid)
    title = await db.scalar(select(MediaItem.title).filter_by(guid=job.game_guid))
    evidence = job.evidence
    plan = {
        k: v
        for k, v in job.plan.items()
        if k in Plan.model_fields
        or k in {"image", "runner_pin", "sharing", "automatic", "packages"}
    }
    in_control = job.operator == actor
    report = None
    if job.phase in manager.ACTIVE_PHASES - {"testing"}:
        try:
            report = (await asyncio.to_thread(storage.setup_report, job.attempt))[
                "state"
            ]
        except (InstallError, OSError):
            report = "unavailable"
    step = job.agent.get("proposal") if in_control else None
    if step:
        step = {
            "approval": step["approval"],
            "operation": {
                k: v for k, v in step["operation"].items() if k != "session_id"
            },
        }
    proposal = job.agent.get("input") if in_control else None
    return {
        **summary(job),
        "game_title": title,
        "owns_session": in_control,
        "session": bool(job.session_id),
        "agent": bool(job.agent.get("grant")),
        "steps": job.agent.get("count"),
        "deadline": job.agent.get("expires") or evidence.get("deadline"),
        "operation": step,
        "proposal": (
            {k: proposal[k] for k in ("approval", "action", "expires")}
            if proposal
            else None
        ),
        "plan": plan,
        "destination": destination(plan["runner"], job.attempt)
        if plan.get("method") == "installer"
        else None,
        "approved_steps": [
            {
                k: v
                for k, v in entry["operation"].items()
                if k
                in {
                    "executable",
                    "arguments",
                    "working",
                    "purpose",
                    "changes",
                    "sha256",
                }
            }
            for entry in evidence.get("steps", [])
        ],
        "checks": len(evidence.get("checks", [])),
        "draft": evidence.get("draft"),
        "writable_bytes": evidence.get("policy", {}).get("writable_bytes", 0),
        "report": report,
        "work": evidence.get("work"),
        "stamp": evidence.get("input", {}).get("stamp"),
        "result": evidence.get("version", {}).get("stamp"),
        "archives": archives.choices(job.manifest["files"])[:300]
        if job.phase == "waiting" and not evidence.get("unpacked")
        else [],
        "archive": evidence.get("unpacked", {}).get("archive")
        or evidence.get("archive")
        or job.plan.get("archive"),
        "package": file_info(files(job, "package")),
        "output": file_info(files(job, "output")),
        "free": await asyncio.to_thread(storage.free_bytes),
        "automatic_build": saved.policy["build"] if saved else None,
        "seats": await access.reserved(db, job),
        "can_cancel": job.phase in manager.CANCELLABLE,
        "can_retry": job.phase in manager.RETRYABLE,
    }


async def review_image(db, job, actor: UUID) -> bytes:
    if job.operator != actor:
        raise HTTPException(403, "takeover_required")
    manager.require(job, "input_review")
    await agent.checked_settings(db, job)
    frame = await agent.image(job, review=True)
    _, _, pixels = await asyncio.to_thread(agent.geometry, frame)
    if pixels != job.agent["input"]["screen"]:
        raise InstallError("screen_changed")
    return frame


async def visible_game(db, game: UUID, user, permissions) -> MediaItem:
    item = await get_visible_media_item(db, game, user, permissions)
    if item.media_type != "GAMES":
        raise HTTPException(404, "game_not_found")
    return item


async def status(db, item, user, permissions):
    if access.reference(item):
        job = await access.read_build(db, item)
        block = await access.restriction(db, job, user, permissions)
        limited = job.plan["sharing"]["seats"]
        if not block and limited and await access.reserved(db, job) >= limited:
            block = "no_build_seat"
        return {
            "state": "shared",
            "restriction": block,
            "edition": job.edition,
            "mods": bool(job.evidence["policy"]["mods"]) and not block,
        }
    if not cp.configured_game_start(item) and await db.scalar(
        select(GameBuild.guid)
        .where(
            GameBuild.game_guid == item.guid,
            GameBuild.phase.notin_(["cancelled", "removed", "superseded"]),
        )
        .limit(1)
    ):
        return {"state": "waiting"}
    return {"state": "none"}
