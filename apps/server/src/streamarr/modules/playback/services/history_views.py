"""Viewing history, resume cards and next episodes for a single viewer."""

import logging
import uuid
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.media.models.media import MediaItem, MediaType
from streamarr.modules.media.schemas.media import MediaItemRead
from streamarr.modules.media.schemas.person import MediaItemBrief
from streamarr.modules.playback.schemas.viewing_history import (
    ContinueWatchingItem,
    PaginatedViewingHistoryResponse,
    ViewingHistoryWithContent,
)
from streamarr.modules.playback.services.viewing_history import (
    Continuation,
    ViewingHistoryService,
    _extract_episode_hierarchy,
)
from streamarr.modules.users.models.user import User
from streamarr.modules.users.schemas.group import EffectivePermissions
from streamarr.shared.extra_data import load_json_object

logger = logging.getLogger(__name__)


class NextUpItem(BaseModel):
    show_guid: uuid.UUID
    show_title: str
    season_number: int | None = None
    episode_number: int | None = None
    action: str
    progress_seconds: int = 0
    episode: MediaItemRead


def playlist_context(extra_data: dict) -> tuple[uuid.UUID | None, int | None]:
    raw_playlist_guid = extra_data.get("playlist_guid") or extra_data.get("playlist_id")
    playlist_guid = None
    if raw_playlist_guid:
        try:
            playlist_guid = uuid.UUID(str(raw_playlist_guid))
        except ValueError:
            playlist_guid = None

    raw_index = extra_data.get("playlist_index")
    playlist_index = None
    if raw_index is not None:
        try:
            playlist_index = int(raw_index)
        except (TypeError, ValueError):
            playlist_index = None
    return playlist_guid, playlist_index


def _media_item_read_shallow(item: MediaItem) -> MediaItemRead:
    return MediaItemRead(
        guid=item.guid,
        title=item.title,
        original_title=item.original_title,
        description=item.description,
        tagline=item.tagline,
        release_date=item.release_date,
        poster_path=item.poster_path,
        backdrop_path=item.backdrop_path,
        content_rating=item.content_rating,
        min_age=item.min_age,
        extra_data=item.extra_data,
        media_type=item.media_type,
        parent_guid=item.parent_guid,
        sequence_number=item.sequence_number,
        availability_status=item.availability_status,
        created_at=item.created_at,
        updated_at=item.updated_at,
        last_searched_at=item.last_searched_at,
        last_metadata_updated_at=item.last_metadata_updated_at,
    )


def _history_to_content(
    item, play: tuple[int, int] = (1, 1)
) -> ViewingHistoryWithContent:
    """Convert a ViewingHistory model to ViewingHistoryWithContent schema."""
    hierarchy = _extract_episode_hierarchy(item.media_item)
    media_item_data = (
        MediaItemRead.model_validate(item.media_item) if item.media_item else None
    )
    extra = load_json_object(item.extra_data)
    playlist_guid, playlist_index = playlist_context(extra)
    is_book = hierarchy["content_type"] == "books"
    cfi = extra.get("cfi") if is_book else None
    marks = extra.get("marks") if is_book else None

    return ViewingHistoryWithContent(
        play_number=play[0],
        play_count=play[1],
        reading_cfi=cfi if isinstance(cfi, str) else None,
        reading_marks=[
            {"position": mark["position"], "label": mark["label"][:120]}
            for mark in marks[:100]
            if isinstance(mark, dict)
            and isinstance(mark.get("position"), str)
            and len(mark["position"]) <= 4096
            and isinstance(mark.get("label"), str)
        ]
        if isinstance(marks, list)
        else None,
        guid=item.guid,
        user_guid=item.user_guid,
        content_type=hierarchy["content_type"],
        movie_guid=hierarchy["movie_guid"],
        episode_guid=hierarchy["episode_guid"],
        playlist_guid=playlist_guid,
        playlist_index=playlist_index,
        progress_seconds=item.progress_seconds,
        duration_seconds=item.duration_seconds,
        progress_percentage=item.progress_percentage,
        is_completed=item.is_completed,
        created_at=item.created_at,
        updated_at=item.updated_at,
        last_watched_at=item.last_watched_at,
        media_item=media_item_data,
        show_title=hierarchy["show_title"],
        show_guid=hierarchy.get("show_guid"),
        season_number=hierarchy["season_number"],
        episode_number=hierarchy["episode_number"],
    )


def _history_to_continue_watching(item: Continuation) -> ContinueWatchingItem:
    """New episodes never inherit a position, duration or playlist from the previous one."""
    hierarchy = _extract_episode_hierarchy(item.media_item)
    song = item.media_item.media_type == MediaType.SONGS
    context = item.music_context
    history = item.history
    playlist_guid, playlist_index = playlist_context(
        load_json_object(history.extra_data if history else None)
    )

    return ContinueWatchingItem(
        guid=history.guid if history else item.media_item.guid,
        content_type=hierarchy["content_type"],
        movie_guid=None if song else hierarchy["movie_guid"],
        song_guid=item.media_item.guid if song else None,
        music_context=MediaItemBrief.model_validate(context) if context else None,
        episode_guid=hierarchy["episode_guid"],
        playlist_guid=playlist_guid,
        playlist_index=playlist_index,
        progress_seconds=history.progress_seconds if history else 0,
        duration_seconds=history.duration_seconds if history else None,
        progress_percentage=history.progress_percentage if history else 0,
        last_watched_at=item.last_watched_at,
        media_item=MediaItemRead.model_validate(item.media_item),
        show_title=hierarchy["show_title"],
        show_guid=hierarchy.get("show_guid"),
        season_number=hierarchy["season_number"],
        episode_number=hierarchy["episode_number"],
    )


async def list_viewing_history(
    db: AsyncSession,
    current_user: User,
    permissions: EffectivePermissions,
    content_type: str | None,
    status: Literal["completed", "in_progress"] | None,
    content_guid: uuid.UUID | None,
    page: int,
    per_page: int,
    current_only: bool = False,
):
    service = ViewingHistoryService(db)
    result = await service.get_paginated(
        user=current_user,
        permissions=permissions,
        content_guid=content_guid,
        content_type=content_type,
        status=status,
        page=page,
        per_page=per_page,
        current_only=current_only,
    )

    return PaginatedViewingHistoryResponse(
        items=[
            _history_to_content(item, result["plays"].get(item.guid, (1, 1)))
            for item in result["items"]
        ],
        total=result["total"],
        page=result["page"],
        per_page=result["per_page"],
        total_pages=result["total_pages"],
    )


async def delete_viewing_history(
    db: AsyncSession, current_user: User, history_guid: uuid.UUID
):
    service = ViewingHistoryService(db)
    try:
        await service.delete(user_guid=current_user.guid, history_guid=history_guid)
        logger.debug(
            "User %s deleted viewing history %s", current_user.guid, history_guid
        )
    except ValueError as e:
        if str(e) == "not_found":
            raise HTTPException(status_code=404, detail="Viewing history not found")
        raise


async def get_continue_watching(
    db: AsyncSession,
    current_user: User,
    permissions: EffectivePermissions,
    content_type: str | None,
    limit: int,
    available_only: bool = False,
):
    service = ViewingHistoryService(db)
    items = await service.get_continue_watching(
        current_user,
        permissions,
        content_type=content_type,
        limit=limit,
        available_only=available_only,
    )
    return [_history_to_continue_watching(item) for item in items]


async def get_next_up(
    db: AsyncSession,
    current_user: User,
    permissions: EffectivePermissions,
    show_guid: uuid.UUID | None,
    limit: int,
    include_unwatched: bool,
):
    service = ViewingHistoryService(db)
    shows = await service.list_top_level_shows(
        current_user, permissions, show_guid, limit
    )
    if show_guid and not shows:
        raise HTTPException(status_code=404, detail="Show not found")
    choices = await service.next_up_for_shows(
        current_user, permissions, shows, include_unwatched=include_unwatched
    )
    return [
        NextUpItem(
            show_guid=show.guid,
            show_title=show.title,
            season_number=number,
            episode_number=episode.sequence_number,
            action=action,
            progress_seconds=progress,
            episode=_media_item_read_shallow(episode),
        )
        for show, episode, number, action, progress in choices
    ]
