"""Resolve a playback source across versions without blocking the event loop."""

import asyncio
from collections.abc import Iterable
from itertools import batched
from pathlib import Path
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from streamarr.modules.acquisition.parsers.release_parser import ReleaseParser
from streamarr.modules.media.models.media import MediaFile, MediaRelease, MediaType
from streamarr.modules.playback.schemas.play_token import VideoQualityWarning
from streamarr.shared.extra_data import load_json_object

_VIDEO = {MediaType.MOVIES, MediaType.SHOWS, MediaType.EPISODES}


def edition_warning(
    media_type: MediaType,
    source: MediaFile | MediaRelease,
    origin: MediaRelease | None = None,
) -> VideoQualityWarning | None:
    """Use the same edition and quality label for streaming and offline copies."""
    if media_type not in _VIDEO:
        return None
    if isinstance(source, MediaFile) and origin is None:
        # A local transport stream can end with .ts. Only inspect the stem.
        kind = ReleaseParser.quality_warning(
            Path(source.file_name or source.file_path).stem, {"source": source.quality}
        )
    else:
        release = source if isinstance(source, MediaRelease) else origin
        if release is None:
            return None
        kind = ReleaseParser.quality_warning(
            release.title, load_json_object(release.release_metadata)
        ) or ReleaseParser.quality_warning(release.quality or "")
    source_id = (
        source.guid
        if isinstance(source, MediaRelease)
        else source.source_release_guid or source.guid
    )
    if kind:
        return {
            "source_id": str(source_id),
            "kind": kind,
            "download": isinstance(source, MediaRelease),
        }
    return None


async def quality_warning(
    db: AsyncSession,
    media_type: MediaType | None,
    source: MediaFile | MediaRelease,
    confirmed: UUID | None,
) -> VideoQualityWarning | None:
    if media_type is None or media_type not in _VIDEO:
        return None
    origin = None
    if isinstance(source, MediaFile) and source.source_release_guid:
        origin = await db.scalar(
            select(MediaRelease)
            .where(
                MediaRelease.guid == source.source_release_guid,
                MediaRelease.media_item_guid == source.media_item_guid,
            )
            .options(
                load_only(
                    MediaRelease.release_metadata,
                    MediaRelease.title,
                    MediaRelease.quality,
                )
            )
        )
    warning = edition_warning(media_type, source, origin)
    if warning and warning["source_id"] != str(confirmed):
        return warning
    return None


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
