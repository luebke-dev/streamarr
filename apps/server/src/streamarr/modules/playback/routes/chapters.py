"""Media chapter endpoints."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from streamarr.api.dependencies import (
    CurrentSuperuser,
    CurrentUser,
    DatabaseSession,
    UserPermissionsDep,
)
from streamarr.modules.media.models.media import MediaItem
from streamarr.modules.playback.services import chapters as chapter_data
from streamarr.modules.playback.services.chapters import (
    ChapterRead,
)
from streamarr.shared.extra_data import load_extra_data

router = APIRouter()


class ChapterUpdate(BaseModel):
    chapters: list[ChapterRead] = []


@router.get("/{item_guid}/chapters", response_model=list[ChapterRead])
async def get_media_chapters(
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
    item_guid: uuid.UUID,
):
    """Get chapter points for a media item."""
    return await chapter_data.get_media_chapters(
        db, current_user, permissions, item_guid
    )


@router.put("/{item_guid}/chapters", response_model=list[ChapterRead])
async def replace_media_chapters(
    db: DatabaseSession,
    current_user: CurrentSuperuser,
    item_guid: uuid.UUID,
    body: ChapterUpdate,
):
    """Replace chapter points for a media item."""
    media_item = await db.get(MediaItem, item_guid)
    if not media_item:
        raise HTTPException(status_code=404, detail="Media item not found")

    chapters = sorted(body.chapters, key=lambda chapter: chapter.start_seconds)
    for current, next_chapter in zip(chapters, chapters[1:], strict=False):
        if (
            current.end_seconds is not None
            and current.end_seconds < current.start_seconds
        ):
            raise HTTPException(status_code=400, detail="Chapter end is before start")
        if current.end_seconds is None:
            current.end_seconds = next_chapter.start_seconds

    if chapters and chapters[-1].end_seconds is not None:
        last = chapters[-1]
        if last.end_seconds < last.start_seconds:
            raise HTTPException(status_code=400, detail="Chapter end is before start")

    extra_data = dict(load_extra_data(media_item))
    extra_data["chapters"] = [
        chapter.model_dump(exclude_none=True) for chapter in chapters
    ]
    media_item.extra_data = extra_data
    await db.commit()
    await db.refresh(media_item)

    return chapter_data.read_chapters(media_item)
