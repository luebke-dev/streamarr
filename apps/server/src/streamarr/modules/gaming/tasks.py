import logging

from streamarr.core.database import sessionmanager
from streamarr.infrastructure.messaging.broker import broker

# Unified media models

logger = logging.getLogger(__name__)


@broker.task(
    task_name="streamarr.worker:audit_game_library", schedule=[{"cron": "17 4 * * *"}]
)
async def audit_game_library() -> dict:
    """Daily metadata and filesystem inspection. Content hashing remains opt-in."""
    from streamarr.modules.gaming.services.game_audit import (
        InspectionBusy,
        run_inspection,
    )

    async with sessionmanager.session() as db:
        try:
            report = await run_inspection(db, scheduled=True)
        except InspectionBusy:
            return {"skipped": True}
    return {
        "incomplete": report["incomplete"],
        "issues": {entry["key"]: entry["count"] for entry in report["issues"]},
    }


@broker.task(
    task_name="streamarr.worker:collect_store_libraries",
    schedule=[{"cron": "* * * * *"}],
)
async def collect_store_libraries() -> int:
    from streamarr.infrastructure.messaging.tick_lock import tick_lock
    from streamarr.modules.gaming.services.store_libraries import collect_pending

    async with tick_lock("gaming:store-libraries", renew=True) as acquired:
        if not acquired:
            return 0
        async with sessionmanager.session() as db:
            return await collect_pending(db)


@broker.task(task_name="streamarr.worker:advance_installation")
async def advance_installation(identifier: str) -> int:
    import asyncio
    from uuid import UUID

    from streamarr.infrastructure.messaging.tick_lock import tick_lock
    from streamarr.modules.gaming.services.installs.worker import work_once

    guid = UUID(identifier)
    async with tick_lock(f"gaming:installation:{guid}", renew=True) as acquired:
        if not acquired:
            return 0
        count = 0
        while count < 24:
            async with sessionmanager.session() as db:
                progress = await work_once(db, guid)
            if not progress:
                break
            count += 1
            if progress[1] > 15:
                break
            # No transaction or DB connection is held between observations.
            await asyncio.sleep(progress[1])
        return count


@broker.task(
    task_name="streamarr.worker:recover_installations",
    schedule=[{"cron": "* * * * *"}],
)
async def recover_installations() -> int:
    from sqlalchemy import select

    from streamarr.infrastructure.messaging.tick_lock import tick_lock
    from streamarr.modules.gaming.models.installations import BuildSeat, GameBuild
    from streamarr.modules.gaming.services.installs import access, queue

    async with tick_lock("gaming:installation-sweep", renew=True) as acquired:
        if not acquired:
            return 0
        async with sessionmanager.session() as db:
            ready = list(
                await db.scalars(
                    select(GameBuild.guid)
                    .where(GameBuild.due_at <= queue.now())
                    .order_by(GameBuild.due_at)
                    .limit(40)
                )
            )
            pinned = await db.scalar(select(BuildSeat.guid).limit(1))
        for guid in ready:
            await advance_installation.kiq(str(guid))
        if pinned:
            async with sessionmanager.session() as db:
                await access.reconcile(db)
                await db.commit()
        return len(ready)
