import logging

from streamarr.infrastructure.messaging.broker import broker
from streamarr.modules.collections.jobs.favorites_monitor import (
    backfill_favorite_monitored_impl,
    tick_favorites_reconcile_impl,
    unmonitor_favorite_impl,
)
from streamarr.modules.collections.jobs.smart_collection import (
    run_smart_collection_rule_impl,
    tick_smart_collections_impl,
)

# Unified media models

logger = logging.getLogger(__name__)


@broker.task(
    task_name="streamarr.worker:tick_smart_collections",
    schedule=[{"cron": "* * * * *"}],
)  # Every minute
async def tick_smart_collections() -> dict:
    """Dispatch due smart-collection rules.

    Implementation lives in workers/smart_collection_worker.py so the
    test suite can drive it without booting taskiq's broker layer.
    """
    enqueued = await tick_smart_collections_impl()
    return {"enqueued": enqueued}


@broker.task(
    task_name="streamarr.worker:run_smart_collection_rule",
    retry_on_error=True,
    delay=15,
)
async def run_smart_collection_rule(rule_guid: str) -> dict:
    """Execute a single smart-collection rule end-to-end."""
    return await run_smart_collection_rule_impl(rule_guid)


@broker.task(
    task_name="streamarr.worker:backfill_favorite_monitored",
    retry_on_error=True,
    delay=30,
)
async def backfill_favorite_monitored(
    root_guid: str, user_guid: str | None = None
) -> dict:
    """Monitor a favorited root's whole subtree and backwards-search it."""
    return await backfill_favorite_monitored_impl(root_guid, user_guid)


@broker.task(
    task_name="streamarr.worker:unmonitor_favorite", retry_on_error=True, delay=15
)
async def unmonitor_favorite(root_guid: str) -> dict:
    """Release the monitoring lock for an unfavorited subtree."""
    return await unmonitor_favorite_impl(root_guid)


@broker.task(
    task_name="streamarr.worker:tick_favorites_reconcile",
    schedule=[{"cron": "0 */6 * * *"}],
)  # Every 6 hours
async def tick_favorites_reconcile() -> dict:
    """Pick up new children of favorited roots + re-acquire lost files."""
    enqueued = await tick_favorites_reconcile_impl()
    return {"enqueued": enqueued}
