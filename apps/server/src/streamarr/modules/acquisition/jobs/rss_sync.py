"""RSS sync scheduled tick (Subsystem 3).

Mirrors smart_collection_worker.py: a Redis-locked tick that runs
RssSyncService.run_once() and records a task event. The master switch
``automation.rss_sync_enabled`` is checked inside the service.
"""

from __future__ import annotations

import logging

from streamarr.core.database import sessionmanager
from streamarr.infrastructure.messaging.task_events import record_worker_task_event
from streamarr.infrastructure.messaging.tick_lock import tick_lock
from streamarr.modules.acquisition.services.rss_sync import RssSyncService

logger = logging.getLogger(__name__)

_LOCK_KEY = "rss_sync:tick:lock"


async def rss_sync_impl() -> dict:
    async with tick_lock(_LOCK_KEY) as acquired:
        if not acquired:
            logger.debug("rss-sync tick skipped (lock held)")
            return {"skipped": "locked"}
        try:
            async with sessionmanager.session() as db:
                result = await RssSyncService(db).run_once()
            payload = result.as_dict()
            if not payload.get("skipped_disabled"):
                await record_worker_task_event(
                    task_id="rss_sync",
                    category="automation",
                    status="completed",
                    message=(
                        f"RSS: polled {payload['indexers_polled']} indexer(s), "
                        f"{payload['feed_items']} item(s), "
                        f"{payload['matched_roots']} matched root(s), "
                        f"{payload['triggered']} favorite checks, "
                        f"{payload.get('watch_searches', 0)} availability searches"
                    ),
                )
            return payload
        except Exception as exc:
            logger.error("rss_sync failed: %s", exc)
            await record_worker_task_event(
                task_id="rss_sync",
                category="automation",
                status="failed",
                message="RSS sync failed",
                error=str(exc),
            )
            raise
