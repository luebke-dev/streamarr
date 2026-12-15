"""Resolve a playback source across versions without blocking the event loop."""

import asyncio
from pathlib import Path
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.models.media import MediaFile


async def local_source(
    db: AsyncSession, item_id: UUID, source_id: UUID | None = None, *, retries: int = 0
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
