"""Recheck operator and installation-agent permissions before each sensitive step."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select

from streamarr.modules.automation.services import assistant as service
from streamarr.modules.gaming.models.installations import SetupRule
from streamarr.modules.users.models.user import User

from .storage import InstallError


async def connection(db, *, automatic=False) -> service.Connection:
    client = service.connection(await service.get_settings(db))
    settings = client.config.installation
    if not settings.enabled:
        raise InstallError("agent_disabled")
    if automatic and not settings.automatic:
        raise InstallError("automatic_disabled")
    return client


async def rule(db, game):
    return await db.scalar(
        select(SetupRule)
        .filter_by(game_guid=game, release="verified")
        .execution_options(populate_existing=True)
    )


async def require_operator(db, actor: UUID | None) -> None:
    if actor is None or not await db.scalar(
        select(User.guid).filter_by(guid=actor, is_active=True, is_superuser=True)
    ):
        raise InstallError("configuration_changed")


async def still_authorized(db, job) -> service.Connection | None:
    await require_operator(db, job.operator)
    if not job.plan.get("automatic"):
        return None
    saved = await rule(db, job.game_guid)
    if (
        not saved
        or saved.operator != job.operator
        or saved.policy["build"] != job.plan["reference"]
        or saved.policy["runner_pin"] != job.plan["runner_pin"]
        or saved.policy["plan"]["trusted_stamp"] != job.plan["trusted_stamp"]
    ):
        raise InstallError("configuration_changed")
    return await connection(db, automatic=True)
