"""Listener-specific queues. Clients still use the standard media playback route."""

from uuid import UUID

from fastapi import APIRouter, Response

from streamarr.api.dependencies import CurrentUser, DatabaseSession, UserPermissionsDep
from streamarr.modules.music.services.listening import (
    MixRequest,
    MusicMix,
    SavedQueue,
    music_mix,
    saved_queue,
)

router = APIRouter()


@router.get("/queue/{song_guid}", response_model=SavedQueue | None)
async def resume_queue(
    song_guid: UUID,
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
    response: Response,
):
    """Last matching queue across this account's devices, with current file access."""
    response.headers["Cache-Control"] = "private, no-store"
    return await saved_queue(db, current_user, permissions, song_guid)


@router.post("/mixes", response_model=MusicMix)
async def build_music_mix(
    body: MixRequest,
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
    response: Response,
):
    """Build on demand from the listener's library. Never request missing releases."""
    response.headers["Cache-Control"] = "private, no-store"
    return await music_mix(db, current_user, permissions, body)
