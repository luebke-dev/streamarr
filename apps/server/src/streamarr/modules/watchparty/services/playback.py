"""Join and synchronize watch parties including the existing member notifications."""

import logging
import uuid
from datetime import UTC, datetime

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.infrastructure.messaging.websocket import get_websocket_manager
from streamarr.modules.users.models.user import User
from streamarr.modules.watchparty.schemas.party import (
    PlaybackSync,
    WatchPartyJoin,
    WatchPartyResponse,
)
from streamarr.modules.watchparty.services.party import WatchPartyService

logger = logging.getLogger(__name__)


# Centralised mapping so the same ValueError phrase always produces the same
# HTTP status. The service layer still raises ``ValueError`` with a
# human-readable message; the endpoint layer translates.
_PARTY_ERROR_RULES: tuple[tuple[str, int], ...] = (
    # Authorization errors → 403
    ("only the host", status.HTTP_403_FORBIDDEN),
    ("not a member", status.HTTP_403_FORBIDDEN),
    ("not authorized", status.HTTP_403_FORBIDDEN),
    # Resource existence → 404
    ("session not found", status.HTTP_404_NOT_FOUND),
    ("member not found", status.HTTP_404_NOT_FOUND),
)


def _party_value_error_status(exc: ValueError) -> int:
    msg = str(exc).lower()
    for needle, code in _PARTY_ERROR_RULES:
        if needle in msg:
            return code
    return status.HTTP_400_BAD_REQUEST


async def join_watch_party(
    data: WatchPartyJoin, db: AsyncSession, current_user: User
) -> WatchPartyResponse:
    service = WatchPartyService(db)
    try:
        result = await service.join_session(
            current_user.guid, data.party_code, party_id=data.party_id
        )
        logger.info("User %s joined watch party %s", current_user.guid, result.guid)
        return result
    except ValueError as e:
        raise HTTPException(status_code=_party_value_error_status(e), detail=str(e))


async def sync_playback(
    session_id: uuid.UUID, sync_data: PlaybackSync, db: AsyncSession, current_user: User
) -> WatchPartyResponse:
    service = WatchPartyService(db)
    try:
        result = await service.sync_playback(session_id, current_user.guid, sync_data)
        logger.info(
            "User %s synced playback for party %s", current_user.guid, session_id
        )

        # Broadcast sync to all party members via WebSocket
        try:
            ws_manager = get_websocket_manager()
            await ws_manager.broadcast_to_resource(
                resource_type="party",
                resource_id=str(session_id),
                event="party_sync",
                data={
                    "party_id": str(session_id),
                    "current_time": sync_data.current_time,
                    "is_playing": sync_data.is_playing,
                    "playback_rate": sync_data.playback_rate,
                    "from_user_id": str(current_user.guid),
                    "timestamp": datetime.now(UTC).isoformat(),
                },
            )
        except Exception:
            logger.warning("Failed to broadcast sync for party %s", session_id)

        return result
    except ValueError as e:
        raise HTTPException(
            status_code=_party_value_error_status(e),
            detail=str(e),
        )
