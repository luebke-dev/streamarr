import asyncio

from streamarr.infrastructure.messaging.broker import broker


@broker.task(
    task_name="streamarr.worker:generate_descriptions", schedule=[{"cron": "* * * * *"}]
)
async def generate_descriptions() -> int:
    """No media text or model output ever enters the broker."""
    from streamarr.core.database import sessionmanager
    from streamarr.infrastructure.messaging.tick_lock import tick_lock
    from streamarr.modules.automation.jobs.descriptions import run_next

    async with tick_lock("assistant:descriptions:tick", renew=True) as acquired:
        if not acquired:
            return 0
        async with sessionmanager.session() as db:
            count = 0
            until = asyncio.get_running_loop().time() + 45
            while (
                count < 20
                and asyncio.get_running_loop().time() < until
                and await run_next(db)
            ):
                count += 1
            return count
