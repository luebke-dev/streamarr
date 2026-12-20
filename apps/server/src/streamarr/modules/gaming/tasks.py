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
