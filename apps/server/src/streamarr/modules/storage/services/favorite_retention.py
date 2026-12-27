"""Mark specific sources when the last favorite is removed, never a library sweep."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from streamarr.modules.collections.services.favorite_scope import (
    protected_items,
    subtree,
)
from streamarr.modules.libraries.models.library import Library
from streamarr.modules.libraries.schemas.library import FavoriteCleanupPolicy
from streamarr.modules.libraries.services.library_paths import library_root_paths
from streamarr.modules.libraries.types.categories import (
    DOWNLOADABLE_CATEGORIES,
    category_for,
)
from streamarr.modules.media.models.media import MediaFile, MediaItem
from streamarr.modules.media.services.probing import metadata_snapshot
from streamarr.modules.playback.services.trickplay import version_key
from streamarr.modules.settings.models.setting import Setting
from streamarr.modules.storage.models import FileRetention
from streamarr.modules.storage.services.retention_files import (
    eligible_path,
    inspect_source,
    matches_registration,
)

logger = logging.getLogger(__name__)


async def read_policy(
    db: AsyncSession, category: str, *, lock: bool = False
) -> FavoriteCleanupPolicy:
    """Never authorize a removal using a worker's settings cache."""
    query = select(col(Setting.value)).where(
        col(Setting.key) == f"plugin.{category.lower()}.favorite_cleanup"
    )
    raw = await db.scalar(query.with_for_update() if lock else query)
    try:
        return FavoriteCleanupPolicy.model_validate(raw if raw is not None else {})
    except ValidationError:
        logger.warning("Ignoring invalid favorite cleanup settings for %s", category)
        return FavoriteCleanupPolicy()


def _pending():
    return (
        delete(FileRetention)
        .where(FileRetention.removed_at.is_(None))
        .execution_options(synchronize_session=False)
    )


async def policy_changing(db: AsyncSession, category: str, config: dict) -> None:
    """Cancel outstanding marks on opt-out. Re-enabling is never retroactive."""
    policy = FavoriteCleanupPolicy.model_validate(config)
    if policy.days and policy.include_manual:
        return
    await read_policy(db, category, lock=True)
    libraries = select(Library.guid).where(func.upper(Library.type) == category.upper())
    cancellation = _pending().where(FileRetention.library_guid.in_(libraries))
    if policy.days:
        cancellation = cancellation.where(
            FileRetention.metadata_snapshot["source_release_guid"].as_string().is_(None)
        )
    await db.execute(cancellation)


async def cancel_marks(db: AsyncSession, root: UUID) -> None:
    tree = subtree(MediaItem.guid == root)
    await db.execute(
        _pending().where(FileRetention.media_item_guid.in_(select(tree.c.guid)))
    )


async def _sources(
    db: AsyncSession, root: UUID, library: Library, policy: FavoriteCleanupPolicy
):
    tree = subtree(MediaItem.guid == root)
    query = (
        select(MediaFile, MediaItem.media_type)
        .join(MediaItem, MediaItem.guid == MediaFile.media_item_guid)
        .where(
            MediaFile.media_item_guid.in_(select(tree.c.guid)),
            (MediaFile.library_guid == library.guid) | MediaFile.library_guid.is_(None),
            ~MediaFile.guid.in_(select(FileRetention.file_guid)),
        )
    )
    if not policy.include_manual:
        query = query.where(MediaFile.source_release_guid.is_not(None))
    rows = (await db.execute(query)).all()
    protected = await protected_items(
        db, {file.media_item_guid for file, _ in rows}, monitored=False
    )
    return [
        file
        for file, media_type in rows
        if file.media_item_guid not in protected
        and category_for(media_type) == library.type.upper()
    ]


def _mark(
    file: MediaFile, library: Library, identity: dict[str, int], now: datetime
) -> FileRetention:
    key = None
    if library.type.upper() in {"MOVIES", "SHOWS"}:
        key = version_key(
            Path(file.file_path), identity["file_size"], identity["modified_ns"]
        )
    return FileRetention(
        file_guid=file.guid,
        media_item_guid=file.media_item_guid,
        library_guid=library.guid,
        file_path=file.file_path,
        marked_at=now,
        identity=identity,
        trickplay_key=key,
        metadata_snapshot=metadata_snapshot(file),
    )


async def mark_unfavorited(db: AsyncSession, root: UUID) -> None:
    """Caller holds the media lock. Only files present at this transition can expire."""
    media_type = await db.scalar(
        select(MediaItem.media_type).where(MediaItem.guid == root)
    )
    category = category_for(media_type)
    if not category or category not in DOWNLOADABLE_CATEGORIES:
        return
    policy = await read_policy(db, category, lock=True)
    if not policy.days or await protected_items(db, {root}, monitored=False):
        return
    libraries = (
        await db.scalars(
            select(Library).where(
                func.upper(Library.type) == category, Library.enabled.is_(True)
            )
        )
    ).all()
    if len(libraries) != 1:
        return
    library = libraries[0]
    sources = await _sources(db, root, library, policy)
    if not sources:
        return
    roots = await library_root_paths(library)
    files = [file for file in sources if eligible_path(file, category, roots)]
    paths = [Path(file.file_path) for file in files]
    identities = await asyncio.to_thread(
        lambda: [inspect_source(path) for path in paths]
    )
    now = datetime.now(UTC)
    for file, identity in zip(files, identities, strict=True):
        if identity and matches_registration(file, identity):
            db.add(_mark(file, library, identity, now))
