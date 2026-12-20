"""Backfill game platforms from ROM paths, and prune non-game (BIOS) items.

Games imported before the platform registry knew about a system (or imported
from an Arr-style metadata dump) land in the library with no ``Platform`` rows
at all, which makes every platform-driven surface — the platform picker, the
"Platforms" page section, ``?platform_id=`` filters — come up empty even though
the ROMs are all present and launchable.

Everything needed is already on disk: a ROM collection is laid out one directory
per system (``roms/atari2600/…``, ``roms/n64/…``), so
:func:`~streamarr.modules.gaming.services.game_platforms.platform_from_path` resolves the
canonical platform for each file without any external metadata provider. This
module turns that into persisted ``Platform`` rows + ``extra_data.platform``
hints, so it is safe to run on a library with no IGDB credentials configured.

It is idempotent: re-running only adds what is missing.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from contextlib import nullcontext
from dataclasses import dataclass, field

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only, selectinload

from streamarr.modules.gaming.models.platform import Platform
from streamarr.modules.gaming.services.game_platforms import (
    is_non_game_path,
    normalize_platform,
    platform_from_path,
    platform_label,
)
from streamarr.modules.media.models.media import MediaFile, MediaItem, MediaType

logger = logging.getLogger(__name__)


@dataclass
class BackfillResult:
    """What a backfill run changed."""

    scanned: int = 0
    platforms_assigned: int = 0
    items_with_platform: int = 0
    unresolved: int = 0
    bios_removed: int = 0
    platforms_created: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, object]:
        return {
            "scanned": self.scanned,
            "platforms_assigned": self.platforms_assigned,
            "items_with_platform": self.items_with_platform,
            "unresolved": self.unresolved,
            "bios_removed": self.bios_removed,
            "platforms_created": sorted(self.platforms_created),
        }


_PAGE_SIZE = 400


async def _game_pages(db: AsyncSession):
    """Keep file lookups and ORM identity sets bounded even for large ROM sets."""
    query = (
        select(MediaItem)
        .options(
            load_only(MediaItem.guid, MediaItem.extra_data),
            selectinload(MediaItem.platforms),
        )
        .where(MediaItem.media_type == MediaType.GAMES)
        .order_by(MediaItem.guid)
        .limit(_PAGE_SIZE)
    )
    after = None
    while True:
        page = query if after is None else query.where(MediaItem.guid > after)
        items = (await db.scalars(page)).all()
        if not items:
            return
        after = items[-1].guid
        paths = defaultdict(list)
        for guid, path in await db.execute(
            select(MediaFile.media_item_guid, MediaFile.file_path).where(
                MediaFile.media_item_guid.in_([item.guid for item in items])
            )
        ):
            if path:
                paths[guid].append(path)
        yield items, paths
        if len(items) < _PAGE_SIZE:
            return


def _assign_platforms(item, paths, platforms, result, dry_run):
    data = item.extra_data if isinstance(item.extra_data, dict) else {}
    hint = normalize_platform(data.get("platform"))
    slugs = {slug for path in paths if (slug := platform_from_path(path))}
    if not slugs and hint:
        slugs.add(hint)
    if not slugs:
        result.unresolved += 1
        return

    existing = {row.name for row in item.platforms}
    for slug in sorted(slugs):
        name = platform_label(slug)
        if name in existing:
            continue
        if name not in platforms:
            platforms[name] = Platform(name=name)
            result.platforms_created.append(name)
        if not dry_run:
            item.platforms.append(platforms[name])
        existing.add(name)
        result.platforms_assigned += 1

    primary = hint if hint in slugs else min(slugs)
    if not dry_run and data.get("platform") != primary:
        item.extra_data = {**data, "platform": primary}
    result.items_with_platform += 1


async def backfill_game_platforms(
    db: AsyncSession,
    *,
    remove_bios: bool = True,
    dry_run: bool = False,
) -> BackfillResult:
    """Assign ROM platforms and optionally prune firmware-only library items.

    A preview only reads the database. It never flushes, commits or rolls
    back the caller's pending changes.
    """
    result = BackfillResult()
    with db.no_autoflush if dry_run else nullcontext():
        platforms = {row.name: row for row in await db.scalars(select(Platform))}
        async for items, paths in _game_pages(db):
            bios = []
            for item in items:
                result.scanned += 1
                files = paths[item.guid]
                playable = [path for path in files if not is_non_game_path(path)]
                if remove_bios and files and not playable:
                    bios.append(item.guid)
                    continue
                _assign_platforms(item, playable, platforms, result, dry_run)
            result.bios_removed += len(bios)
            if not dry_run:
                await db.flush()
                if bios:
                    await db.execute(delete(MediaItem).where(MediaItem.guid.in_(bios)))

    if not dry_run:
        await db.commit()
    logger.info("Game platform backfill: %s", result.as_dict())
    return result
