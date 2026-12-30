"""Revalidate a physical file under the same media locks used by favorite changes."""

import asyncio
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import NamedTuple
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from streamarr.infrastructure.storage.files import pinned_directory
from streamarr.modules.acquisition.services.events import record_file
from streamarr.modules.collections.services.favorite_scope import (
    favorite_owners,
    lock_lineage,
    protected_items,
)
from streamarr.modules.media.models.media import MediaFile
from streamarr.modules.playback.services import trickplay
from streamarr.modules.settings.models.setting import Setting
from streamarr.modules.storage.models import FileRetention
from streamarr.modules.storage.services.media_usage import media_in_use
from streamarr.modules.storage.services.retention_files import (
    file_identity,
    inspect_source,
    matches_registration,
    remove_source,
)
from streamarr.modules.users.services.permission import PermissionService


class CleanupFile(NamedTuple):
    guid: UUID
    item: UUID
    path: str
    size: int | None
    created: datetime
    updated: datetime

    def matches(self, row: MediaFile) -> bool:
        return self == (
            row.guid,
            row.media_item_guid,
            row.file_path,
            row.file_size,
            row.created_at,
            row.updated_at,
        )


@dataclass(frozen=True)
class Removal:
    rows: int = 0
    bytes_freed: int = 0
    protected: bool = False


async def candidates(
    db: AsyncSession, root: str, *, before: datetime | None = None
) -> list[CleanupFile]:
    """Keep immutable snapshots across per-path commits, without loading probe data."""
    directory = Path(root)
    if (
        not directory.is_absolute()
        or directory == directory.parent
        or ".." in directory.parts
    ):
        raise ValueError("Cleanup requires a specific absolute directory")
    query = select(
        MediaFile.guid,
        MediaFile.media_item_guid,
        MediaFile.file_path,
        MediaFile.file_size,
        MediaFile.created_at,
        MediaFile.updated_at,
    ).where(
        MediaFile.file_path.startswith(str(directory) + "/", autoescape=True),
        MediaFile.file_path.not_in(select(FileRetention.file_path)),
    )
    if before is not None:
        query = query.where(MediaFile.created_at < before)
    return [CleanupFile(*row) for row in await db.execute(query)]


async def _permanent_favorite(db: AsyncSession, lineage: set[UUID]) -> bool:
    owners = (await db.scalars(favorite_owners(lineage))).all()
    if not owners:
        return False
    # A worker's settings cache can predate the click. Read the current switch
    # inside the lock, even when monitoring or library promotion is still queued.
    if await db.scalar(
        select(Setting.value).where(col(Setting.key) == "favorites.permanent")
    ):
        return True
    permissions = PermissionService(db)
    for owner in owners:
        if (await permissions.resolve_user_permissions(owner)).favorites_permanent:
            return True
    return False


async def _current_files(
    db: AsyncSession, group: list[CleanupFile], keep: CleanupFile | None
) -> list[MediaFile]:
    """Any new, changed or protected reference vetoes removal of the entire path."""
    path = group[0].path
    match = MediaFile.file_path == path
    paths = {path}
    if keep:
        if keep.path == path:
            return []
        paths.add(keep.path)
        match = or_(match, MediaFile.guid == keep.guid)
    query = (
        select(MediaFile)
        .where(match)
        .order_by(MediaFile.guid)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    current = {row.guid: row for row in await db.scalars(query)}
    if keep:
        other = current.pop(keep.guid, None)
        if not other or not keep.matches(other):
            return []
        identity = await asyncio.to_thread(inspect_source, Path(keep.path))
        if not identity or not matches_registration(other, identity):
            return []
    if len(current) != len(group) or any(
        f.guid not in current or not f.matches(current[f.guid]) for f in group
    ):
        return []
    if await db.scalar(
        select(FileRetention.file_path)
        .where(FileRetention.file_path.in_(paths))
        .limit(1)
    ):
        return []
    return list(current.values())


def _identity(path: Path) -> dict[str, int] | None:
    with pinned_directory(path.parent) as parent:
        try:
            identity = file_identity(parent, path.name)
        except FileNotFoundError:
            return None
    if not identity:
        raise OSError("Expected a non-empty regular media file")
    return identity


async def remove_candidate(
    db: AsyncSession, group: list[CleanupFile], *, keep: CleanupFile | None = None
) -> Removal:
    """Expire a complete group of old downloads or a single redundant copy."""
    items = {f.item for f in group}
    path = Path(group[0].path)
    async with db.begin():
        lineage = await lock_lineage(db, items)
        if not items.issubset(lineage):
            return Removal()
        if await protected_items(db, items, favorites=keep is not None) or (
            not keep and await _permanent_favorite(db, lineage)
        ):
            return Removal(protected=True)
        files = await _current_files(db, group, keep)
        if not files or await media_in_use(db, lineage, str(path)):
            return Removal()
        identity = await asyncio.to_thread(_identity, path)
        if identity and not all(matches_registration(f, identity) for f in files):
            return Removal()
        event = "duplicate" if keep else "expired"
        for file in files:
            record_file(
                db, file.media_item_guid, event if identity else "missing", str(path)
            )
            await db.delete(file)
        await db.flush()
        if identity:
            await asyncio.to_thread(remove_source, path, identity)
    if identity and not keep:
        await asyncio.to_thread(trickplay.purge, str(path))
    return Removal(
        rows=len(files), bytes_freed=identity["file_size"] if identity else 0
    )
