"""One atomic switch after a clean launch. Never modify a player's home."""

from __future__ import annotations

import asyncio
from uuid import UUID

from sqlalchemy import select

from streamarr.modules.acquisition.services.acquisition import note
from streamarr.modules.acquisition.services.availability_requests import (
    relevant_requests,
)
from streamarr.modules.acquisition.services.review_alerts import commit_notices
from streamarr.modules.gaming.models.installations import (
    BuildReceipt,
    BuildSeat,
    GameBuild,
)
from streamarr.modules.gaming.services import store_libraries
from streamarr.modules.media.models.media import (
    AvailabilityStatus,
    MediaFile,
    MediaItem,
)
from streamarr.modules.media.services.media import MediaService
from streamarr.shared.extra_data import load_extra_data

from . import access, queue, recipe, storage
from .contracts import Sharing
from .storage import InstallError


async def notify(db, job: GameBuild, game: MediaItem) -> None:
    """Dedupe watchers and download requesters, including a retry of the same event."""
    rows = list(
        await db.scalars(
            select(BuildReceipt).filter_by(build=job.guid).with_for_update()
        )
    )
    watchers = await relevant_requests(db, game, released=False)
    already = {r.requester for r in rows if r.notified_at}
    owners = {r.requester for r in rows if r.requester and not r.notified_at}
    owners.update(case.user_guid for case in watchers)
    recipients = {
        user for user in owners if await access.allowed_recipient(db, game, job, user)
    }
    for case in watchers:
        if case.user_guid in recipients:
            case.status = "available"
            note(case, None, "")
    for row in rows:
        if not row.notified_at and row.requester in recipients:
            row.notified_at = queue.now()
    # A new watch is an explicit new request. Replayed download receipts are not.
    recipients.difference_update(already - {case.user_guid for case in watchers})
    job.due_at = None
    await commit_notices(db, recipients, game.title, "requests", "game_ready")


def proof(job: GameBuild):
    policy = job.evidence.get("policy")
    checks = job.evidence.get("checks", [])
    if (
        not job.profile
        or not job.plan.get("runner_pin")
        or not policy
        or len(checks) != 2
        or checks[0]["session"] == checks[1]["session"]
        or any(check["signature"] != recipe.test_key(job) for check in checks)
    ):
        raise InstallError("test_incomplete")
    base = storage.folder(job.attempt, setup=False)
    if (base / "ready").read_text() != policy["stamp"] or not (base / "files").is_dir():
        raise InstallError("changed_package")
    if not storage.same_control(job.attempt, policy):
        raise InstallError("changed_package")


def sharing(job: GameBuild, rules: Sharing | None) -> None:
    if rules is None:
        raise InstallError("sharing_required")
    if (
        job.source in store_libraries.SUPPORTED
        and not rules.requires_separate_installation
    ):
        if not rules.seats or not rules.players:
            raise InstallError("verify_store")
    job.plan = {**job.plan, "sharing": rules.model_dump(mode="json")}


async def publish(db, job, actor: UUID, rules: Sharing | None):
    await recipe.runtime(db, job.plan["runner"], job.plan["image"])
    await asyncio.to_thread(proof, job)
    if job.phase == "review" or rules is not None:
        sharing(job, rules)
    if job.plan["sharing"]["requires_separate_installation"]:
        raise InstallError("separate_installation")

    game = await db.get(
        MediaItem, job.game_guid, with_for_update=True, populate_existing=True
    )
    data = dict(load_extra_data(game))
    old = access.reference(game)
    fallback = data.get("coordinator")
    if old:
        previous = await access.read_build(db, game, lock=True)
        if not previous or previous.guid == job.guid:
            raise InstallError("installation_changed")
        previous.phase = "superseded"
        previous.due_at = None
        fallback = previous.evidence.get("original")
    rollback = job.phase == "superseded"
    job.evidence = {**job.evidence, "original": fallback}
    job.phase = "published"
    job.operator = actor
    job.approved_at = queue.now()
    job.reason = None
    job.due_at = queue.now()
    game.extra_data = {**data, "coordinator": job.profile}
    game.availability_status = AvailabilityStatus.AVAILABLE
    queue.history(db, job, "Rollback" if rollback else "Published", actor)
    await db.commit()
    await notify(db, job, game)
    await MediaService(db).metadata_committed(game)


async def retire(db, job, actor: UUID):
    """Retirement and deletion are separate durable operations. An old build stays playable until exit."""
    await access.reconcile(db, required_host=job.host)
    if await db.scalar(select(BuildSeat.guid).filter_by(build=job.guid).limit(1)):
        raise InstallError("build_busy")
    game = await db.get(
        MediaItem, job.game_guid, with_for_update=True, populate_existing=True
    )
    if access.reference(game) == job.guid:
        if job.profile != load_extra_data(game).get("coordinator"):
            raise InstallError("installation_changed")
        data = dict(load_extra_data(game))
        if fallback := job.evidence.get("original"):
            data["coordinator"] = fallback
        else:
            data.pop("coordinator", None)
            if not await db.scalar(
                select(MediaFile.guid).filter_by(media_item_guid=game.guid).limit(1)
            ):
                game.availability_status = AvailabilityStatus.UNKNOWN
        game.extra_data = data
    job.phase = "removing"
    job.due_at = queue.now()
    job.operator = actor
    queue.history(db, job, "Uninstall approved", actor)
    await db.commit()
    await MediaService(db).metadata_committed(game)
