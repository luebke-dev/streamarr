"""Small, read-only aggregates for the administrator overview."""

import asyncio

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from streamarr.modules.downloads.models.downloader import Downloader
from streamarr.modules.gaming.models.container_profile import ContainerProfile
from streamarr.modules.gaming.services.container_profiles import by_reference
from streamarr.modules.gaming.services.game_platforms import PC_SUPPORT_FILE
from streamarr.modules.indexers.models.indexer import Indexer
from streamarr.modules.libraries.models.library import Library
from streamarr.modules.libraries.types import (
    get_all_media_item_types,
    get_available_media_types,
)
from streamarr.modules.libraries.types.categories import category_for
from streamarr.modules.media.models.media import (
    AvailabilityStatus,
    MediaFile,
    MediaItem,
    MediaType,
)
from streamarr.modules.media.services.media_hierarchy import show_tree_types
from streamarr.modules.storage.services.storage_cleanup import storage_alerts
from streamarr.modules.users.models.user import User


async def _game_counts(db: AsyncSession) -> tuple[int, int, dict[str, int]]:
    # Collapse variants before counting titles. A launcher may also own files.
    files = (
        select(
            MediaFile.media_item_guid.label("guid"),
            func.count()
            .filter(
                ~func.lower(MediaFile.file_path).regexp_match(PC_SUPPORT_FILE.pattern)
            )
            .label("playable"),
        )
        .join(MediaItem, MediaItem.guid == MediaFile.media_item_guid)
        .where(MediaItem.media_type == MediaType.GAMES)
        .group_by(MediaFile.media_item_guid)
        .subquery()
    )
    games = (
        select(
            MediaItem.extra_data["coordinator"]["profile"].as_string().label("profile"),
            MediaItem.availability_status.label("status"),
            (files.c.playable > 0).label("has_files"),
        )
        .outerjoin(files, files.c.guid == MediaItem.guid)
        .where(MediaItem.media_type == MediaType.GAMES)
        .subquery()
    )
    profiles = by_reference(
        await db.execute(
            select(ContainerProfile.guid, ContainerProfile.name, ContainerProfile.kind)
        )
    )
    rows = await db.execute(select(*games.c, func.count()).group_by(*games.c))
    total = present = 0
    available = {"pc": 0, "retro": 0, "other": 0}
    for ref, status, has_files, count in rows:
        profile = profiles.get(ref)
        kind = profile.kind if profile else None
        retro = ref == "retro" or kind == "libretro"
        launcher = kind and not retro and status == AvailabilityStatus.AVAILABLE
        # NULL means no file record. False means only installer data.
        if has_files is False and not launcher:
            continue
        total += count
        if has_files:
            present += count
        if has_files or launcher:
            category = "retro" if retro else "pc" if kind else "other"
            available[category] += count
    return total, present, available


async def dashboard_summary(db: AsyncSession) -> dict:
    # Count tracks and books under their parents, but not nested show records.
    kinds = (
        MediaType.MOVIES,
        MediaType.SHOWS,
        MediaType.SONGS,
        MediaType.BOOKS,
    )
    # One row per title with files, including legacy SHOWS-only trees.
    parent = aliased(MediaItem)
    owner = case(
        (
            MediaItem.media_type.in_(show_tree_types()),
            func.coalesce(parent.parent_guid, MediaItem.parent_guid, MediaItem.guid),
        ),
        (MediaItem.media_type == MediaType.AUDIOBOOK_CHAPTERS, MediaItem.parent_guid),
        else_=MediaItem.guid,
    )
    owners = (
        select(owner.label("guid"))
        .select_from(MediaFile)
        .join(MediaItem, MediaItem.guid == MediaFile.media_item_guid)
        .outerjoin(parent, parent.guid == MediaItem.parent_guid)
        .distinct()
        .subquery()
    )
    catalog = await db.execute(
        select(MediaItem.media_type, func.count(), func.count(owners.c.guid))
        .outerjoin(owners, owners.c.guid == MediaItem.guid)
        .where(
            MediaItem.media_type.in_(kinds),
            (MediaItem.media_type != MediaType.SHOWS) | MediaItem.parent_guid.is_(None),
        )
        .group_by(MediaItem.media_type)
    )
    # Index sizes are cheap and don't require walking network mounts on the API thread.
    sizes = await db.execute(
        select(MediaItem.media_type, func.sum(MediaFile.file_size))
        .join(MediaFile, MediaFile.media_item_guid == MediaItem.guid)
        .where(MediaItem.media_type.in_(get_all_media_item_types()))
        .group_by(MediaItem.media_type)
    )
    counts: dict[str, int] = {}
    with_files: dict[str, int] = {}
    for kind, count, present in catalog:
        counts[kind.value] = count
        with_files[kind.value] = present

    counts["GAMES"], with_files["GAMES"], games = await _game_counts(db)
    indexed = {kind.value: int(size or 0) for kind, size in sizes}
    catalog_bytes: dict[str, int] = {}
    for kind, size in indexed.items():
        category = category_for(kind)
        key = "SONGS" if category == "MUSIC" else category or "OTHER"
        catalog_bytes[key] = catalog_bytes.get(key, 0) + size
    return {
        "storage_alerts": await asyncio.to_thread(storage_alerts),
        "catalog": counts,
        "available_games": games,
        "catalog_with_files": with_files,
        "catalog_bytes": catalog_bytes,
        "indexed_bytes": indexed,
        "users": await db.scalar(select(func.count()).select_from(User)),
        "libraries": await db.scalar(
            select(func.count())
            .select_from(Library)
            .where(Library.enabled, Library.type.in_(get_available_media_types()))
        ),
        "indexers": await db.scalar(
            select(func.count()).select_from(Indexer).where(Indexer.enabled)
        ),
        "downloaders": await db.scalar(select(func.count()).select_from(Downloader)),
    }
