"""Resolve a playback source across versions without blocking the event loop."""

import asyncio
from collections.abc import Iterable
from itertools import batched
from pathlib import Path
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from streamarr.modules.media.models.media import MediaFile


async def local_source(
    db: AsyncSession,
    item_id: UUID,
    source_id: UUID | None = None,
    *,
    retries: int = 0,
    game_platform: str | None = None,
) -> MediaFile | None:
    query = select(MediaFile).filter_by(media_item_guid=item_id)
    if source_id is not None:
        query = query.filter_by(guid=source_id)
    sources = (
        await db.scalars(
            query.order_by(
                MediaFile.quality_rank.desc().nullslast(),
                MediaFile.created_at.desc(),
                MediaFile.guid,
            )
        )
    ).all()
    if game_platform:
        from streamarr.modules.gaming.services.game_platforms import platform_from_path

        sources = [
            source
            for source in sources
            if platform_from_path(source.file_path, source.format) == game_platform
        ]
    if not sources:
        return None
    # An importer may still be renaming a file. Try every version before waiting.
    for attempt in range(retries + 1):
        if attempt:
            await asyncio.sleep(1)
        for source in sources:
            if await asyncio.to_thread(Path(source.file_path).is_file):
                return source
    return None


async def available_local_items(db: AsyncSession, guids: Iterable[UUID]) -> set[UUID]:
    """Batch-check a queue on disk before asking a client to start local playback."""

    def on_disk(rows):
        return {guid for guid, path in rows if path and Path(path).is_file()}

    result = set()
    for batch in batched(dict.fromkeys(guids), 500, strict=False):
        rows = (
            await db.execute(
                select(MediaFile.media_item_guid, MediaFile.file_path).where(
                    MediaFile.media_item_guid.in_(batch)
                )
            )
        ).all()
        result.update(await asyncio.to_thread(on_disk, rows))
    return result


async def registered_files(
    db: AsyncSession, paths: Iterable[Path]
) -> dict[Path, list[MediaFile]]:
    """Check every owner in bounded queries without loading file metadata or probe JSON."""
    result: dict[Path, list[MediaFile]] = {}
    for batch in batched(dict.fromkeys(map(str, paths)), 500, strict=False):
        query = (
            select(MediaFile)
            .where(MediaFile.file_path.in_(batch))
            .options(load_only(MediaFile.file_path, MediaFile.media_item_guid))
        )
        for row in await db.scalars(query):
            result.setdefault(Path(row.file_path), []).append(row)
    return result
