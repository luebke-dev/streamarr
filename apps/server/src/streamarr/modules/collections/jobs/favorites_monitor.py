"""Favorites monitoring + backwards-search orchestrator (Subsystem 2).

Three impls (registered as @broker.task wrappers in worker.py):

  * ``backfill_favorite_monitored`` — on favorite, monitor the whole
    subtree of the favorited root and fan out search + auto-download for
    every missing leaf (the "backwards search").
  * ``unmonitor_favorite`` — on unfavorite, release the monitoring lock
    for the subtree (never deletes files).
  * ``tick_favorites_reconcile`` — 6h sweep: pick up newly-appeared
    children of favorited roots and re-acquire lost monitored leaves.

Impls are exposed (not decorated) so tests can drive them without taskiq.
Mirrors the lock/session/event shape of smart_collection_worker.py.
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime

from sqlalchemy import Select, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.core.database import sessionmanager
from streamarr.infrastructure.messaging.task_events import record_worker_task_event
from streamarr.infrastructure.messaging.tick_lock import tick_lock
from streamarr.infrastructure.observability.monitoring import (
    MonitoringService,
    enqueue_backfill,
    favorite_autodownload_enabled,
    favorite_missing_leaves,
    favorite_writable,
)
from streamarr.modules.collections.services.favorite_scope import (
    lock_lineage,
    protected_items,
    subtree,
)
from streamarr.modules.media.models.media import MediaItem
from streamarr.modules.settings.services.store import SettingsService

logger = logging.getLogger(__name__)

_RECONCILE_LOCK_KEY = "favorites_monitor:reconcile:lock"
_RECONCILE_LOCK_TTL = 900
_BACKFILL_LOCK_TTL = 300  # a big series fan-out takes a while


async def _collect_subtree(db: AsyncSession, root_guid: str) -> list[tuple]:
    try:
        root_uuid = uuid.UUID(str(root_guid))
    except ValueError:
        return []
    cte = subtree(MediaItem.guid == root_uuid)
    rows = (await db.execute(select(cte.c.guid, cte.c.parent_guid))).all()
    return [(r[0], r[1]) for r in rows]


def _leaf_guids(rows: list[tuple]) -> list:
    """A node is a leaf if it is not the parent of any collected node."""
    parents = {r[1] for r in rows if r[1] is not None}
    return [r[0] for r in rows if r[0] not in parents]


async def _reconcile_roots(db: AsyncSession) -> int:
    roots = MonitoringService.favorite_roots_query()
    count = await db.scalar(roots.with_only_columns(func.count(MediaItem.guid)))
    if count:
        tree = subtree(MediaItem.guid.in_(roots.with_only_columns(MediaItem.guid)))
        await _set_monitored(db, select(tree.c.guid), monitored=True)
    return count or 0


async def _backfill_cap(db: AsyncSession) -> int:
    """How many non-favourite leaves one sweep may re-acquire (0 = none)."""
    try:
        value = await SettingsService(db).get(
            "automation.backfill_max_per_run", 0
        )
        return max(0, int(value or 0))
    except Exception:
        return 0


async def _set_monitored(
    db: AsyncSession, guids: list | Select, *, monitored: bool
) -> int:
    """Bulk set/clear monitored for guids, never clobbering manual monitors."""
    if isinstance(guids, list) and not guids:
        return 0
    if monitored:
        values = {
            "monitored": True,
            "monitored_source": "favorite",
            "monitored_reconciled_at": datetime.now(UTC),
        }
    else:
        values = {
            "monitored": False,
            "monitored_source": None,
            "monitored_reconciled_at": None,
        }
    stmt = (
        update(MediaItem)
        .where(MediaItem.guid.in_(guids))
        .where(*favorite_writable())
        .execution_options(synchronize_session=False)
        .values(**values)
    )
    if not monitored:
        stmt = stmt.where(MediaItem.monitored_source == "favorite")
    res = await db.execute(stmt)
    await db.commit()
    return res.rowcount or 0


async def backfill_favorite_monitored_impl(
    root_guid: str, user_guid: str | None = None
) -> dict:
    lock_key = f"favorites_monitor:backfill:{root_guid}"
    async with tick_lock(lock_key, _BACKFILL_LOCK_TTL, raise_on_error=True) as acquired:
        if not acquired:
            return {"skipped": "locked", "root": root_guid}
        return await _backfill(root_guid, user_guid)


async def _backfill(root_guid: str, user_guid: str | None) -> dict:
    try:
        async with sessionmanager.session() as db:
            if user_guid:
                # A queued favorite job can arrive after the matching removal.
                from streamarr.modules.collections.services.list import ListService

                root_id = uuid.UUID(str(root_guid))
                await lock_lineage(db, {root_id})
                if not await ListService(db).is_in_favorites(user_guid, root_id):
                    return {"skipped": "favorite_removed", "root": root_guid}
            rows = await _collect_subtree(db, root_guid)
            if not rows:
                return {"skipped": "root_gone", "root": root_guid}
            all_guids = [r[0] for r in rows]
            monitored_n = await _set_monitored(db, all_guids, monitored=True)

            leaves = _leaf_guids(rows)
            missing = await favorite_missing_leaves(db, leaves)
            fan_out_enabled = await favorite_autodownload_enabled(db)

        searched = (
            await enqueue_backfill(missing, user_guid) if fan_out_enabled else 0
        )
        await record_worker_task_event(
            task_id="backfill_favorite_monitored",
            category="favorites_monitor",
            status="completed",
            message=(
                f"Monitored {monitored_n} item(s); "
                + (
                    f"searched {searched} missing leaf/leaves"
                    if fan_out_enabled
                    else f"{len(missing)} missing (auto-download disabled)"
                )
                + f" ({len(leaves)} leaves, root {root_guid})"
            ),
        )
        return {
            "root": root_guid,
            "monitored": monitored_n,
            "leaves": len(leaves),
            "searched": searched,
        }
    except Exception as exc:
        logger.error("backfill_favorite_monitored failed for %s: %s", root_guid, exc)
        await record_worker_task_event(
            task_id="backfill_favorite_monitored",
            category="favorites_monitor",
            status="failed",
            message=f"Backfill failed for {root_guid}",
            error=str(exc),
        )
        raise


async def unmonitor_favorite_impl(root_guid: str) -> dict:
    from streamarr.modules.collections.services.list import ListService

    try:
        async with sessionmanager.session() as db:
            await lock_lineage(db, {uuid.UUID(str(root_guid))})
            if await db.scalar(ListService.favorite_owners(uuid.UUID(str(root_guid)))):
                return {"skipped": "still_favorited", "root": root_guid}
            rows = await _collect_subtree(db, root_guid)
            if not rows:
                return {"skipped": "root_gone", "root": root_guid}
            guids = {r[0] for r in rows}
            keep = await protected_items(db, guids, monitored=False)
            cleared = await _set_monitored(db, list(guids - keep), monitored=False)
        logger.info("Unmonitored %d item(s) under root %s", cleared, root_guid)
        return {"root": root_guid, "unmonitored": cleared}
    except Exception as exc:
        logger.error("unmonitor_favorite failed for %s: %s", root_guid, exc)
        raise


async def tick_favorites_reconcile_impl() -> int:
    """6h sweep: monitor newly-appeared children of favorited roots and
    re-acquire monitored leaves that lost their file."""
    async with tick_lock(_RECONCILE_LOCK_KEY, _RECONCILE_LOCK_TTL) as acquired:
        if not acquired:
            return 0
        async with sessionmanager.session() as db:
            if not await SettingsService(db).get(
                "favorites.monitor_enabled", True
            ):
                logger.debug("favorites reconcile disabled via settings")
                return 0

            svc = MonitoringService(db)

            # 1) New children of favorited roots become monitored.
            root_count = await _reconcile_roots(db)

            # 2) Re-acquire monitored leaves missing a file (only when
            #    auto-download is enabled — monitoring always reconciles).
            missing: list = []
            fan_out_enabled = await favorite_autodownload_enabled(db)
            if fan_out_enabled:
                missing = await svc.missing_guids(limit=500, source="favorite")

                # Bounded backlog fill for the rest of the library (imported
                # from Sonarr/Radarr). Other sources only move when an operator sets a
                # per-run cap, so a single sweep can never queue terabytes
                # again. The cap counts only this second pass.
                backfill_cap = await _backfill_cap(db)
                backfill_added = 0
                for source in ("imported", "manual"):
                    remaining = backfill_cap - backfill_added
                    if remaining <= 0:
                        break
                    batch = await svc.missing_guids(limit=remaining, source=source)
                    missing.extend(batch)
                    backfill_added += len(batch)

        enqueued = await enqueue_backfill(missing, None) if missing else 0
        if enqueued or root_count:
            await record_worker_task_event(
                task_id="favorites_reconcile",
                category="favorites_monitor",
                status="completed",
                message=(
                    f"Reconciled {root_count} root(s); "
                    + (
                        f"re-acquiring {enqueued} missing leaf/leaves"
                        if fan_out_enabled
                        else "auto-download disabled"
                    )
                ),
            )
        return enqueued
