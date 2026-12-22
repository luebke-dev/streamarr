"""Per-item user data endpoints."""

import uuid

from fastapi import APIRouter, BackgroundTasks

from streamarr.api.dependencies import CurrentUser, DatabaseSession, UserPermissionsDep
from streamarr.modules.media.services.media_access import (
    get_visible_media_item as _get_visible_media_item,
)
from streamarr.modules.users.services import media_state as media_state
from streamarr.modules.users.services.media_state import (
    MediaUserData,
    MediaUserDataUpdate,
    apply_media_user_data_update,
)

router = APIRouter()


@router.get("/{item_guid}/user-data", response_model=MediaUserData)
async def get_media_user_data(
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
    item_guid: uuid.UUID,
):
    """Get the current user's per-item favorite and playstate data."""
    return await media_state.get_media_user_data(
        db, current_user, permissions, item_guid
    )


@router.put("/{item_guid}/user-data", response_model=MediaUserData)
async def update_media_user_data(
    background_tasks: BackgroundTasks,
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
    item_guid: uuid.UUID,
    body: MediaUserDataUpdate,
):
    """Update the current user's per-item favorite and playstate data."""
    return await media_state.update_media_user_data(
        background_tasks, db, current_user, permissions, item_guid, body
    )


@router.post("/{item_guid}/played", response_model=MediaUserData)
async def mark_media_played(
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
    item_guid: uuid.UUID,
):
    """Mark an item played for the current user."""
    media_item = await _get_visible_media_item(db, item_guid, current_user, permissions)
    return await apply_media_user_data_update(
        db, current_user, media_item, MediaUserDataUpdate(is_played=True)
    )


@router.delete("/{item_guid}/played", response_model=MediaUserData)
async def mark_media_unplayed(
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
    item_guid: uuid.UUID,
):
    """Mark an item unplayed for the current user."""
    media_item = await _get_visible_media_item(db, item_guid, current_user, permissions)
    return await apply_media_user_data_update(
        db, current_user, media_item, MediaUserDataUpdate(is_played=False)
    )


@router.post("/{item_guid}/favorite", response_model=MediaUserData)
async def mark_media_favorite(
    background_tasks: BackgroundTasks,
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
    item_guid: uuid.UUID,
):
    """Add an item to the current user's favorites."""
    media_item = await _get_visible_media_item(db, item_guid, current_user, permissions)
    return await apply_media_user_data_update(
        db,
        current_user,
        media_item,
        MediaUserDataUpdate(is_favorite=True),
        background_tasks,
    )


@router.delete("/{item_guid}/favorite", response_model=MediaUserData)
async def mark_media_unfavorite(
    background_tasks: BackgroundTasks,
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
    item_guid: uuid.UUID,
):
    """Remove an item from the current user's favorites."""
    media_item = await _get_visible_media_item(db, item_guid, current_user, permissions)
    return await apply_media_user_data_update(
        db,
        current_user,
        media_item,
        MediaUserDataUpdate(is_favorite=False),
        background_tasks,
    )


@router.post("/{item_guid}/like", response_model=MediaUserData)
async def mark_media_liked(
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
    item_guid: uuid.UUID,
):
    """Like an item for the current user."""
    media_item = await _get_visible_media_item(db, item_guid, current_user, permissions)
    return await apply_media_user_data_update(
        db, current_user, media_item, MediaUserDataUpdate(is_liked=True)
    )


@router.delete("/{item_guid}/like", response_model=MediaUserData)
async def mark_media_unliked(
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
    item_guid: uuid.UUID,
):
    """Unlike an item for the current user."""
    media_item = await _get_visible_media_item(db, item_guid, current_user, permissions)
    return await apply_media_user_data_update(
        db, current_user, media_item, MediaUserDataUpdate(is_liked=False)
    )
