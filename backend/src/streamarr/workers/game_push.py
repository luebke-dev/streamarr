"""Immediate updates on explicit actions and reconciliation for server-side changes."""

from streamarr.database import sessionmanager
from streamarr.services import game_push
from streamarr.workers.runtime import broker
from streamarr.workers.tick_lock import tick_lock


@broker.task(schedule=[{"cron": "* * * * *"}])
async def sync_game_push(owner: str | None = None) -> None:
    async with sessionmanager.session() as db:
        policy = await game_push.inactivity_settings(db)
    if owner:
        await game_push.sync_owner(owner, policy, explicit=True)
    else:
        async with tick_lock("streamarr:game-push:tick") as acquired:
            if acquired:
                await game_push.sync_registered(policy)
