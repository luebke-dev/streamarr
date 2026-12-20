import logging

from streamarr.infrastructure.messaging.broker import broker
from streamarr.modules.automation.jobs.mass_operation import (
    run_mass_operation_rule_impl,
    tick_mass_operations_impl,
)

# Unified media models

logger = logging.getLogger(__name__)


@broker.task(
    task_name="streamarr.worker:tick_mass_operations",
    schedule=[{"cron": "*/5 * * * *"}],
)  # Every 5 minutes
async def tick_mass_operations() -> dict:
    """Dispatch due mass-operation rules."""
    enqueued = await tick_mass_operations_impl()
    return {"enqueued": enqueued}


@broker.task(
    task_name="streamarr.worker:run_mass_operation_rule", retry_on_error=True, delay=30
)
async def run_mass_operation_rule(rule_guid: str, dry_run: bool = False) -> dict:
    """Execute a single mass-operation rule."""
    return await run_mass_operation_rule_impl(rule_guid, dry_run)
