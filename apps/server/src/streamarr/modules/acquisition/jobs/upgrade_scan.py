"""Upgrade-scan scheduled tick (Subsystem 3).

Redis-locked tick mirroring smart_collection_worker.py. Batch size is
``automation.upgrade_scan_batch_size``; the master switch
``automation.upgrades_enabled`` is checked inside the service.
"""

from __future__ import annotations

import logging

from streamarr.core.database import sessionmanager
from streamarr.infrastructure.messaging.task_events import record_worker_task_event
from streamarr.infrastructure.messaging.tick_lock import tick_lock
from streamarr.modules.acquisition.services.upgrade_scan import UpgradeScanService
from streamarr.modules.settings.services.store import SettingsService

logger = logging.getLogger(__name__)

_LOCK_KEY = "upgrade_scan:tick:lock"


async def tick_upgrade_scan_impl() -> dict:
    async with tick_lock(_LOCK_KEY) as acquired:
        if not acquired:
            logger.debug("upgrade-scan tick skipped (lock held)")
            return {"skipped": "locked"}
        try:
            async with sessionmanager.session() as db:
                batch = int(
                    await SettingsService(db).get(
                        "automation.upgrade_scan_batch_size", 25
                    )
                    or 25
                )
                result = await UpgradeScanService(db).scan_batch(batch)
            payload = result.as_dict()
            if not payload.get("skipped_disabled"):
                await record_worker_task_event(
                    task_id="upgrade_scan",
                    category="automation",
                    status="completed",
                    message=(
                        f"Upgrade scan: {payload['candidates']} candidate(s), "
                        f"{payload['enqueued']} enqueued, "
                        f"{payload['skipped_cutoff_met']} at cutoff, "
                        f"{payload['skipped_active_dl']} downloading"
                    ),
                )
            return payload
        except Exception as exc:
            logger.error("upgrade_scan failed: %s", exc)
            await record_worker_task_event(
                task_id="upgrade_scan",
                category="automation",
                status="failed",
                message="Upgrade scan failed",
                error=str(exc),
            )
            raise
