import logging
import uuid

from fastapi import APIRouter, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.api.dependencies import (
    CurrentUser,
    DatabaseSession,
    UserPermissionsDep,
)
from streamarr.modules.media.models.media import (
    MediaItem,
)
from streamarr.modules.media.schemas.media import (
    MediaItemRead,
)
from streamarr.modules.media.services.media import MediaService
from streamarr.modules.media.services.media_access import (
    can_read_media,
    require_media_read_access,
)
from streamarr.modules.playback.services.show_resume import (
    ShowResumeError,
    ShowResumeService,
)

logger = logging.getLogger(__name__)

router = APIRouter()


@router.get("/shows/{show_guid}/resume")
async def get_show_resume_episode(
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
    show_guid: uuid.UUID,
):
    """Get the recommended episode to play next for a show."""
    resume_service = ShowResumeService(db)
    show = await resume_service.get_show(show_guid)
    if not show:
        raise HTTPException(status_code=404, detail="Show not found")

    require_media_read_access(
        current_user,
        permissions,
        show,
        hide_age_denials=True,
    )

    try:
        resume = await resume_service.get_resume_episode(
            show_guid,
            user_guid=current_user.guid,
            visible=lambda item: can_read_media(current_user, permissions, item),
        )
    except ShowResumeError as exc:
        raise HTTPException(status_code=404, detail=exc.detail) from exc

    return {
        "episode": MediaItemRead.model_validate(resume.episode),
        "action": resume.action,
        "season_number": resume.season_number,
        "episode_number": resume.episode_number,
        "progress_seconds": resume.progress_seconds,
    }


# ==================== Episode Navigation ====================


async def _get_episode_or_raise(db: AsyncSession, episode_guid: uuid.UUID) -> MediaItem:
    """Validate that the given GUID is a child item (episode/track)."""
    item = await MediaService(db).get_media_item(episode_guid)
    if not item:
        raise HTTPException(status_code=404, detail="Episode not found")
    if not item.parent_guid:
        raise HTTPException(
            status_code=400, detail="This endpoint is only for episodes"
        )
    return item


async def _episode_navigation(
    db: AsyncSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
    episode_guid: uuid.UUID,
    directions: tuple[bool, ...],
):
    anchor = await _get_episode_or_raise(db, episode_guid)
    require_media_read_access(current_user, permissions, anchor, hide_age_denials=True)
    return await MediaService(db).episode_navigation(
        anchor,
        directions=directions,
        visible=lambda item: can_read_media(current_user, permissions, item),
    )


@router.get("/{episode_guid}/episode-navigation")
async def get_episode_navigation(
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
    episode_guid: uuid.UUID,
):
    return await _episode_navigation(
        db, current_user, permissions, episode_guid, (False, True)
    )


@router.get("/{episode_guid}/next-episode", deprecated=True)
async def get_next_episode(
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
    episode_guid: uuid.UUID,
):
    return await _episode_navigation(
        db, current_user, permissions, episode_guid, (True,)
    )


@router.get("/{episode_guid}/previous-episode", deprecated=True)
async def get_previous_episode(
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
    episode_guid: uuid.UUID,
):
    return await _episode_navigation(
        db, current_user, permissions, episode_guid, (False,)
    )


# ==================== File Operations ====================
