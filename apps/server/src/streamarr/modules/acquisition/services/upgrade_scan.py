"""Periodic upgrade scan (Subsystem 3).

Walks monitored leaves (oldest-searched first for fairness), skips those
whose profile cutoff is already met or that have an active download, and
fans out a forced re-search + upgrade attempt. The actual "is this a real
improvement?" decision is enforced downstream by
AutoDownloadService/QualityProfileService — the scan only schedules work.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.infrastructure.messaging.broker import worker_task
from streamarr.modules.acquisition.services import upgrade_interfaces as ui
from streamarr.modules.downloads.queries import has_active_download
from streamarr.modules.settings.services.store import SettingsService

logger = logging.getLogger(__name__)


@dataclass
class UpgradeScanResult:
    candidates: int = 0
    skipped_cutoff_met: int = 0
    skipped_active_dl: int = 0
    enqueued: int = 0
    skipped_disabled: bool = False
    errors: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "candidates": self.candidates,
            "skipped_cutoff_met": self.skipped_cutoff_met,
            "skipped_active_dl": self.skipped_active_dl,
            "enqueued": self.enqueued,
            "skipped_disabled": self.skipped_disabled,
            "errors": self.errors,
        }


class UpgradeScanService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def scan_batch(self, limit: int) -> UpgradeScanResult:
        res = UpgradeScanResult()
        sset = SettingsService(self.db)
        if not await sset.get("automation.upgrades_enabled", False):
            res.skipped_disabled = True
            return res

        leaves = await ui.iter_monitored_leaves(
            self.db, limit=limit, order_by_oldest_searched=True
        )
        res.candidates = len(leaves)

        due: list[str] = []
        for mi in leaves:
            if await has_active_download(self.db, mi.guid):
                res.skipped_active_dl += 1
                continue
            if await ui.cutoff_met(self.db, mi):
                res.skipped_cutoff_met += 1
                continue
            due.append(str(mi.guid))

        if due:
            for guid in due:
                try:
                    await worker_task("run_upgrade_search").kiq(guid)
                    res.enqueued += 1
                except Exception as exc:
                    res.errors.append(f"enqueue {guid}: {exc}")
        return res


async def run_upgrade_search_impl(media_item_guid: str) -> dict:
    """Force a fresh release search then attempt a profile-gated upgrade."""
    from streamarr.core.database import sessionmanager
    from streamarr.modules.acquisition.services.release_search import (
        ReleaseSearchService,
    )

    async with sessionmanager.session() as db:
        await ReleaseSearchService(db).search_and_store_releases(
            media_item_guid, None, force=True
        )
        return await upgrade_cached(db, media_item_guid)


async def upgrade_cached(db: AsyncSession, media_item_guid: str) -> dict:
    """Apply the same upgrade policy after an RSS or scheduled search."""
    from uuid import UUID

    from streamarr.modules.acquisition.services.auto_download import AutoDownloadService
    from streamarr.modules.acquisition.services.quality_profile import (
        QualityProfileService,
    )

    existing = await QualityProfileService(db).best_existing_file(UUID(media_item_guid))
    result = None
    if existing is not None:
        result = await AutoDownloadService(db).auto_download(
            media_item_guid,
            upgrade=True,
            replace_media_file_guid=str(existing.guid),
            search_missing=False,
        )
    return {"media_item": media_item_guid, "dispatched": bool(result)}
