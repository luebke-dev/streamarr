"""Read chapter markers from stored media metadata."""

from __future__ import annotations

import math
import uuid

from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.media.models.media import MediaItem
from streamarr.modules.media.services.media_access import (
    get_visible_media_item as _get_visible_media_item,
)
from streamarr.modules.playback.services.trickplay import chapters_from_probe
from streamarr.modules.users.models.user import User
from streamarr.modules.users.schemas.group import EffectivePermissions
from streamarr.shared.extra_data import load_extra_data, load_json_object


class ChapterRead(BaseModel):
    title: str | None = None
    start_seconds: float = Field(ge=0)
    end_seconds: float | None = Field(default=None, ge=0)
    image_path: str | None = None


def read_chapters(
    media_item: MediaItem, *, probe_data: str | None = None
) -> list[ChapterRead]:
    # Respect edits (including clearing the chapters). Some library scans only
    # store ffprobe chapters on the file, with timestamps in start_time/end_time.
    extra = load_extra_data(media_item)
    if probe_data and "chapters" not in extra and "chapter_points" not in extra:
        extra = {"chapters": chapters_from_probe(load_json_object(probe_data))}
    return _parse_chapters(extra)


def _parse_chapters(extra_data: dict) -> list[ChapterRead]:
    raw_chapters = extra_data.get("chapters") or extra_data.get("chapter_points") or []
    if not isinstance(raw_chapters, list):
        return []

    chapters: list[ChapterRead] = []
    for index, raw in enumerate(raw_chapters):
        if not isinstance(raw, dict):
            continue
        start = (
            raw.get("start_seconds")
            if raw.get("start_seconds") is not None
            else raw.get("start")
        )
        if start is None:
            start = raw.get("time")
        try:
            start_seconds = float(start)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(start_seconds) or start_seconds < 0:
            continue

        end = (
            raw.get("end_seconds")
            if raw.get("end_seconds") is not None
            else raw.get("end")
        )
        try:
            end_seconds = float(end) if end is not None else None
        except (TypeError, ValueError):
            end_seconds = None
        if end_seconds is not None and (
            not math.isfinite(end_seconds) or end_seconds < start_seconds
        ):
            continue

        title = raw.get("title") or raw.get("name") or raw.get("label")
        chapters.append(
            ChapterRead(
                title=title if isinstance(title, str) else f"Chapter {index + 1}",
                start_seconds=start_seconds,
                end_seconds=end_seconds,
                image_path=raw.get("image_path") or raw.get("thumbnail_path"),
            )
        )

    return sorted(chapters, key=lambda chapter: chapter.start_seconds)


async def get_media_chapters(
    db: AsyncSession,
    current_user: User,
    permissions: EffectivePermissions,
    item_guid: uuid.UUID,
):
    media_item = await _get_visible_media_item(db, item_guid, current_user, permissions)
    return read_chapters(media_item)
