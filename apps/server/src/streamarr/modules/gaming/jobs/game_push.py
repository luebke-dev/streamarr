"""Immediate updates on explicit actions and reconciliation for server-side changes."""

from streamarr.core.database import sessionmanager
from streamarr.infrastructure.messaging.broker import broker
from streamarr.infrastructure.messaging.tick_lock import tick_lock
from streamarr.modules.gaming.services import game_push


@broker.task(
    task_name="streamarr.workers.game_push:sync_game_push",
    schedule=[{"cron": "* * * * *"}],
)
async def sync_game_push(owner: str | None = None) -> None:
    async with sessionmanager.session() as db:
        policy = await game_push.inactivity_settings(db)
    if owner:
        await game_push.sync_owner(owner, policy, explicit=True)
    else:
        async with tick_lock("streamarr:game-push:tick") as acquired:
            if acquired:
                await game_push.sync_registered(policy)
