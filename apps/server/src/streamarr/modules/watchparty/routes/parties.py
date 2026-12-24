"""API endpoints for watch parties."""

import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException, Response, status

from streamarr.api.dependencies import CurrentSuperuser, CurrentUser, DatabaseSession
from streamarr.api.rate_limit import join_rate_limit
from streamarr.infrastructure.messaging.websocket import get_websocket_manager
from streamarr.modules.watchparty.schemas.party import (
    PartyController,
    PlaybackSync,
    WatchPartyAdminResponse,
    WatchPartyCreate,
    WatchPartyDirectory,
    WatchPartyJoin,
    WatchPartyResponse,
    WatchPartyUpdate,
)
from streamarr.modules.watchparty.services import events, games
from streamarr.modules.watchparty.services import playback as party_controls
from streamarr.modules.watchparty.services.party import WatchPartyService
from streamarr.modules.watchparty.services.playback import _party_value_error_status

logger = logging.getLogger(__name__)

router = APIRouter()


@router.post("", response_model=WatchPartyResponse, status_code=status.HTTP_201_CREATED)
async def create_watch_party(
    data: WatchPartyCreate,
    db: DatabaseSession,
    current_user: CurrentUser,
) -> WatchPartyResponse:
    """
    Create a new group watch session.

    Creates a session for synchronized viewing with other users.
    The creator becomes the host with full control.
    """
    service = WatchPartyService(db)
    try:
        result = await service.create_session(current_user.guid, data)
        logger.info("User %s created watch party %s", current_user.guid, result.guid)
        return result
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.post(
    "/join",
    response_model=WatchPartyResponse,
    dependencies=[Depends(join_rate_limit)],
)
async def join_watch_party(
    data: WatchPartyJoin,
    db: DatabaseSession,
    current_user: CurrentUser,
) -> WatchPartyResponse:
    """Join a currently discoverable party by ID or present a private invitation code."""
    return await party_controls.join_watch_party(data, db, current_user)


@router.get("", response_model=WatchPartyDirectory)
async def list_watch_parties(
    db: DatabaseSession,
    current_user: CurrentUser,
    response: Response,
) -> WatchPartyDirectory:
    """List active groups available to this viewer under the current server policy."""
    response.headers["Cache-Control"] = "private, no-store"
    return await WatchPartyService(db).directory(current_user.guid)


@router.get("/{session_id}", response_model=WatchPartyResponse)
async def get_watch_party(
    session_id: uuid.UUID,
    db: DatabaseSession,
    current_user: CurrentUser,
) -> WatchPartyResponse:
    """
    Get detailed information about a specific session.

    Includes current playback state and member list.
    """
    service = WatchPartyService(db)
    try:
        session = await service.get_session(session_id, current_user.guid)
    except ValueError as exc:
        raise HTTPException(_party_value_error_status(exc), detail=str(exc)) from exc

    if not session:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Session not found"
        )
    return session


@router.post("/{session_id}/controller", status_code=status.HTTP_204_NO_CONTENT)
async def change_game_controller(
    session_id: uuid.UUID,
    data: PartyController,
    db: DatabaseSession,
    current_user: CurrentUser,
) -> Response:
    """Claim, release or hand over a pad on the current game without reconnecting."""
    await games.change_controller(db, session_id, current_user.guid, data)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{session_id}/sync", response_model=WatchPartyResponse)
async def sync_playback(
    session_id: uuid.UUID,
    sync_data: PlaybackSync,
    db: DatabaseSession,
    current_user: CurrentUser,
) -> WatchPartyResponse:
    """
    Update playback state for a session.

    Synchronizes playback position, play/pause state, and playback rate
    across all session members.

    Only the host (or members if allow_control is enabled) can update playback.
    """
    return await party_controls.sync_playback(session_id, sync_data, db, current_user)


@router.patch("/{session_id}", response_model=WatchPartyResponse)
async def update_watch_party(
    session_id: uuid.UUID,
    data: WatchPartyUpdate,
    db: DatabaseSession,
    current_user: CurrentUser,
) -> WatchPartyResponse:
    """
    Update watch party settings (host only).

    Can update name, allow_control, media_id, and media_type.
    """
    service = WatchPartyService(db)
    try:
        result = await service.update_session(session_id, current_user.guid, data)

        if data.game_mode is not None or data.allow_control is not None:
            await events.roster_changed(session_id)
        if data.media_id is not None:
            await events.media_changed(
                session_id,
                current_user.guid,
                data.media_id,
                result.media_type,
                result.media_title,
            )
        return result
    except ValueError as e:
        raise HTTPException(status_code=_party_value_error_status(e), detail=str(e))


@router.post("/{session_id}/heartbeat", status_code=status.HTTP_204_NO_CONTENT)
async def session_heartbeat(
    session_id: uuid.UUID,
    db: DatabaseSession,
    current_user: CurrentUser,
):
    """
    Send a heartbeat to indicate the user is still connected.

    Should be called periodically (e.g., every 10-30 seconds) to maintain
    connection status.
    """
    service = WatchPartyService(db)
    if not await service.heartbeat(session_id, current_user.guid):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Session not found")


@router.delete(
    "/{session_id}/members/{user_id}", status_code=status.HTTP_204_NO_CONTENT
)
async def kick_member(
    session_id: uuid.UUID,
    user_id: uuid.UUID,
    db: DatabaseSession,
    current_user: CurrentUser,
):
    """
    Remove a member from the watch party (host only).
    """
    service = WatchPartyService(db)
    try:
        await service.kick_member(session_id, current_user.guid, user_id)
        logger.info(
            "User %s kicked user %s from party %s",
            current_user.guid,
            user_id,
            session_id,
        )
    except ValueError as e:
        raise HTTPException(status_code=_party_value_error_status(e), detail=str(e))

    # Broadcast kick event to all party members via WebSocket
    ws_manager = get_websocket_manager()
    await ws_manager.broadcast_to_resource(
        resource_type="party",
        resource_id=str(session_id),
        event="party_member_kicked",
        data={
            "party_id": str(session_id),
            "kicked_user_id": str(user_id),
        },
    )


@router.delete("/{session_id}/leave", status_code=status.HTTP_204_NO_CONTENT)
async def leave_watch_party(
    session_id: uuid.UUID,
    db: DatabaseSession,
    current_user: CurrentUser,
):
    """
    Leave a group session.

    If the host leaves, the session will be ended for all members.
    """
    service = WatchPartyService(db)
    await service.leave_session(current_user.guid, session_id)
    logger.info("User %s left watch party %s", current_user.guid, session_id)


@router.delete("/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
async def end_watch_party(
    session_id: uuid.UUID,
    db: DatabaseSession,
    current_user: CurrentUser,
):
    """
    End a group session (host only).

    Terminates the session and disconnects all members.
    """
    service = WatchPartyService(db)
    try:
        await service.end_session(session_id, host_id=current_user.guid)
        logger.info("User %s ended watch party %s", current_user.guid, session_id)
    except ValueError as e:
        code = _party_value_error_status(e)
        detail = str(e)
        raise HTTPException(status_code=code, detail=detail)


# Admin endpoints


@router.get("/admin/all", response_model=list[WatchPartyAdminResponse])
async def admin_list_watch_parties(
    db: DatabaseSession,
    _: CurrentSuperuser,
) -> list[WatchPartyAdminResponse]:
    """
    List all active watch parties (admin only).
    """
    service = WatchPartyService(db)
    return await service.get_all_active_sessions()


@router.delete("/admin/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
async def admin_end_watch_party(
    session_id: uuid.UUID,
    db: DatabaseSession,
    _: CurrentSuperuser,
):
    """
    Force-end a watch party (admin only).
    """
    service = WatchPartyService(db)
    try:
        await service.admin_end_session(session_id)
        logger.info("Admin force-ended watch party %s", session_id)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
