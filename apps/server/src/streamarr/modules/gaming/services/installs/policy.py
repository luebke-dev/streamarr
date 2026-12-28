"""A reviewed recipe may be reused only for a matching game and verified files."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from streamarr.modules.gaming.models.installations import SetupRule
from streamarr.modules.users.models.user import User

from . import agent, manager, queue
from .contracts import Draft, Plan
from .storage import InstallError


async def rule(db, game):
    return await db.scalar(
        select(SetupRule)
        .filter_by(game_guid=game, release="verified")
        .execution_options(populate_existing=True)
    )


async def set_rule(db, job, actor: UUID, enable: bool) -> None:
    if enable:
        manager.require(job, "review", "published")
        await agent.connection(db, automatic=True)
        if job.plan["method"] != "installer":
            raise InstallError("installer_required")
        values = {k: v for k, v in job.plan.items() if k in Plan.model_fields}
        plan = Plan.model_validate(
            {**values, "agent": True, "trusted_stamp": job.evidence["input"]["stamp"]}
        )
        policy = {
            "plan": plan.model_dump(mode="json"),
            "image": job.plan["image"],
            "runner_pin": job.plan["runner_pin"],
            "build": str(job.guid),
            "reviewed": job.evidence.get("reviewed", []),
            "draft": job.evidence["draft"],
            "expected_result": job.evidence["version"]["stamp"],
        }
        await db.execute(
            insert(SetupRule)
            .values(
                game_guid=job.game_guid,
                release="verified",
                operator=actor,
                policy=policy,
            )
            .on_conflict_do_update(
                index_elements=["game_guid", "release"],
                set_={"policy": policy, "operator": actor, "created_at": queue.now()},
            )
        )
    elif existing := await rule(db, job.game_guid):
        await db.delete(existing)
    queue.history(
        db,
        job,
        "Automatic setup enabled" if enable else "Automatic setup disabled",
        actor,
    )
    await db.commit()


async def matching(db, job) -> bool:
    if job.source != "download" or not job.manifest.get("exact"):
        return False
    saved = await rule(db, job.game_guid)
    if not saved:
        return False
    user = await db.get(User, saved.operator)
    if not user or not user.is_active or not user.is_superuser:
        return False
    await agent.connection(db, automatic=True)
    plan = Plan.model_validate(saved.policy["plan"])
    await manager.stage(db, job, plan, user.guid)
    if job.plan["image"] != saved.policy["image"]:
        raise InstallError("runner_changed")
    job.plan = {
        **job.plan,
        "reviewed": saved.policy["reviewed"],
        "runner_pin": saved.policy["runner_pin"],
        "automatic": True,
        "reference": saved.policy["build"],
        "expected_draft": saved.policy["draft"],
        "expected_result": saved.policy["expected_result"],
    }
    return True


async def require_operator(db, actor: UUID | None) -> None:
    if actor is None or not await db.scalar(
        select(User.guid).filter_by(guid=actor, is_active=True, is_superuser=True)
    ):
        raise InstallError("configuration_changed")


async def still_authorized(db, job) -> None:
    await require_operator(db, job.operator)
    if not job.plan.get("automatic"):
        return
    saved = await rule(db, job.game_guid)
    if (
        not saved
        or saved.operator != job.operator
        or saved.policy["build"] != job.plan["reference"]
        or saved.policy["runner_pin"] != job.plan["runner_pin"]
        or saved.policy["plan"]["trusted_stamp"] != job.plan["trusted_stamp"]
    ):
        raise InstallError("configuration_changed")
    await agent.connection(db, automatic=True)


def approved_draft(job) -> Draft:
    return Draft.model_validate(job.plan["expected_draft"])
