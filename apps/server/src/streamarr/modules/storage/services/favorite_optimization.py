"""Find and prepare permanent movie/episode copies using the existing worker."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

import httpx
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.acquisition.models.media_watch import ArchivedFile
from streamarr.modules.acquisition.services.auto_download import AutoDownloadService
from streamarr.modules.acquisition.services.quality_profile import QualityProfileService
from streamarr.modules.collections.services.favorite_scope import favorite_ids, subtree
from streamarr.modules.computing.services.media_probe import probe_local_file
from streamarr.modules.computing.services.runners import Unavailable as HostUnavailable
from streamarr.modules.libraries.models.library import Library
from streamarr.modules.libraries.schemas.library import FavoriteOptimizationPolicy
from streamarr.modules.libraries.services.library_scanner import LibraryScanBusy
from streamarr.modules.media.models.media import MediaFile, MediaItem, MediaType
from streamarr.modules.settings.services.store import SettingsService
from streamarr.modules.storage.services import optimization_archive as archive
from streamarr.modules.storage.services import optimization_files as files
from streamarr.modules.storage.services import optimization_jobs as jobs
from streamarr.modules.storage.services import optimization_plan as plans
from streamarr.modules.storage.services.favorite_retention import read_optimization
from streamarr.modules.storage.services.retention_files import (
    inspect_source,
    matches_registration,
)

logger = logging.getLogger(__name__)
_CATEGORIES = {"MOVIES": MediaType.MOVIES, "SHOWS": MediaType.EPISODES}
_WORKING = MediaFile.optimization["state"].as_string()
_ARCHIVE = ArchivedFile.optimization["state"].as_string()


async def _direct(
    db: AsyncSession, file: MediaFile, policy: FavoriteOptimizationPolicy, info: dict
) -> bool:
    """Prefer a permitted, ready-made release to a local encode, through normal acquisition."""
    if policy.video_codec == "keep" or not await SettingsService(db).get(
        "automation.upgrades_enabled", False
    ):
        return False
    service = AutoDownloadService(db)
    item = await service.selection.load_media_item(
        str(file.media_item_guid), refresh=True
    )
    if not item or not await service._is_eligible(item, upgrade=True):
        return False
    current = await QualityProfileService(db).best_existing_file(item.guid)
    if not current or current.guid != file.guid:
        return False
    plan = await service.plan_release(item, None)
    if (
        not plan
        or not plans.preferred_release(plan.release, policy)
        or plan.release.guid == file.source_release_guid
    ):
        return False
    # Re-check the policy and the favorite after the indexer request.
    checked, fresh = await archive.lock_source(db, item.guid, file.file_path, info)
    if not await archive.wanted(db, checked, fresh, info):
        raise archive.Unavailable("Selection changed during release lookup")
    return bool(
        await service.queue_plan(
            plan, None, upgrade=True, replace_media_file_guid=str(file.guid)
        )
    )


async def _begin(
    db: AsyncSession,
    file: MediaFile,
    library_id: UUID,
    category: str,
    policy: FavoriteOptimizationPolicy,
) -> str:
    path = Path(file.file_path)
    info = {
        "category": category,
        "library_guid": str(library_id),
        "file_guid": str(file.guid),
        "policy": policy.model_dump(mode="json"),
    }
    file, current = await archive.lock_source(
        db, file.media_item_guid, file.file_path, info
    )
    if current != policy or not await archive.wanted(db, file, current, info):
        raise archive.Unavailable("No longer eligible")
    await db.commit()
    identity = await asyncio.to_thread(inspect_source, path)
    if not identity or not matches_registration(file, identity):
        return await jobs.defer(db, file, 60, "changed")
    probe = await probe_local_file(str(path), db=db)
    if not probe:
        return await jobs.defer(db, file, 60, "unprobed")
    spec = plans.plan(str(path), probe, policy)
    if not spec:
        return await jobs.defer(db, file, 30 * 24 * 60, "unchanged")
    if spec["video_codec"] != "copy" and await _direct(db, file, policy, info):
        return await jobs.defer(db, file, 60, "download")
    await asyncio.to_thread(files.check_space, files.TEMP, identity["file_size"])
    return await jobs.start(
        db, file, {**info, "spec": spec, "identity": identity, "probe": probe}
    )


async def _candidates(db: AsyncSession, now: datetime):
    libraries = (
        await db.execute(
            select(Library.guid, Library.type).where(
                Library.enabled.is_(True), func.upper(Library.type).in_(_CATEGORIES)
            )
        )
    ).all()
    active = {}
    conditions = []
    for library_id, name in libraries:
        category = name.upper()
        policy = await read_optimization(db, category)
        if policy.enabled:
            media_type = _CATEGORIES[category]
            active[media_type] = (library_id, category, policy)
            conditions.append(
                (MediaItem.media_type == media_type)
                & (
                    MediaFile.library_guid.is_(None)
                    | (MediaFile.library_guid == library_id)
                )
            )
    if not conditions:
        return []
    tree = subtree(MediaItem.guid.in_(favorite_ids()))
    rows = await db.execute(
        select(MediaFile.guid, MediaItem.media_type)
        .join(MediaItem, MediaItem.guid == MediaFile.media_item_guid)
        .where(
            or_(*conditions),
            MediaFile.media_item_guid.in_(select(tree.c.guid)),
            or_(MediaFile.optimization.is_(None), _WORKING == "waiting"),
            or_(
                MediaFile.optimization_due_at.is_(None),
                MediaFile.optimization_due_at <= now,
            ),
            or_(
                *(
                    func.lower(MediaFile.file_path).endswith(ext)
                    for ext in plans.CONTAINERS
                )
            ),
        )
        .order_by(MediaFile.optimization_due_at.asc().nulls_first(), MediaFile.guid)
        .limit(6)
    )
    return [(guid, *active[media_type]) for guid, media_type in rows]


async def _recover(db: AsyncSession, now: datetime) -> None:
    ids = list(
        await db.scalars(
            select(ArchivedFile.guid)
            .where(
                ArchivedFile.optimization.is_not(None),
                or_(
                    _ARCHIVE.in_(("prepared", "restoring", "restored")),
                    ArchivedFile.restore_until <= now,
                ),
            )
            # Incomplete exchanges go first. If some expired originals have
            # changed on disk, keep giving the others a chance on every tick.
            .order_by(ArchivedFile.restore_until.is_not(None), func.random())
            .limit(16)
        )
    )
    for token in ids:
        try:
            await archive.resume(db, token)
            await db.commit()
        except (ValueError, OSError, LibraryScanBusy):
            await db.rollback()
            logger.debug("Favorite recovery deferred for %s", token)


async def _process(db: AsyncSession, guid: UUID, *selection) -> str:
    file = await db.get(MediaFile, guid, populate_existing=True)
    if not file:
        return "missing"
    try:
        if selection:
            return await _begin(db, file, *selection)
        return await jobs.poll(db, file)
    except (HostUnavailable, httpx.HTTPError):
        # A timeout may have happened after dispatch. The persisted job
        # token lets the next tick reconcile that request without a duplicate.
        await db.rollback()
        return "offline"
    except (
        ValueError,
        OSError,
        TypeError,
        KeyError,
        OverflowError,
        LibraryScanBusy,
    ) as exc:
        await db.rollback()
        logger.info("Deferring favorite %s (%s)", guid, type(exc).__name__)
        file = await db.get(MediaFile, guid, populate_existing=True)
        if file and (file.optimization or {}).get("state") in (
            None,
            "running",
            "waiting",
        ):
            return await jobs.defer(db, file, 15, "deferred")
        return "recovery"


async def tick(db: AsyncSession) -> dict:
    """No extra queue. One short tick, at most one background encode at a time."""
    now = datetime.now(UTC)
    await _recover(db, now)
    running = await db.scalar(
        select(MediaFile.guid)
        .where(MediaFile.optimization.is_not(None), _WORKING == "running")
        .limit(1)
    )
    if running:
        return {"result": await _process(db, running)}
    count = 0
    for candidate in await _candidates(db, now):
        count += 1
        status = await _process(db, *candidate)
        if status in {"running", "offline", "download"}:
            return {"result": status, "checked": count}
    return {"result": "idle", "checked": count}
