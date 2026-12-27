"""Listener-specific queues. Clients still use the standard media playback route."""

from uuid import UUID

from fastapi import APIRouter, Response

from streamarr.api.clients import ActivityCaller, limited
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
    caller: ActivityCaller,
    response: Response,
    device_guid: UUID | None = None,
):
    """Last matching accessible queue, optionally limited to one of this account's players."""
    response.headers["Cache-Control"] = "private, no-store"
    queue = await saved_queue(
        db,
        caller.user,
        await caller.permissions(db),
        song_guid,
        device_guid=device_guid,
    )
    if caller.client:
        if not queue:
            return limited(None)
        return limited(
            queue.model_dump(
                mode="json",
                include={
                    "order": True,
                    "index": True,
                    "repeat": True,
                    "tracks": {
                        "__all__": {
                            "guid",
                            "title",
                            "artist",
                            "album_title",
                            "media_type",
                        }
                    },
                },
            )
        )
    return queue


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
