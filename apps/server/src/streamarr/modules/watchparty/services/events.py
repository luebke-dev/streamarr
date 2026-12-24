"""Shared notifications for a new playback target in an existing party."""

import logging

from streamarr.infrastructure.messaging.websocket import get_websocket_manager

logger = logging.getLogger(__name__)


async def media_changed(party_id, owner, media_id, media_type, title):
    await _notify(
        party_id,
        "party_media_changed",
        {
            "media_id": str(media_id),
            "media_type": media_type,
            "media_title": title,
            "from_user_id": str(owner),
        },
    )


async def roster_changed(party_id):
    await _notify(party_id, "party_roster_changed", {})


async def _notify(party_id, event, data):
    # Publish only after commit. Membership and access are checked again by
    # the receiver. Neither game attachment tickets nor codes go on this bus.
    try:
        manager = get_websocket_manager()
        if manager:
            await manager.broadcast_to_resource(
                resource_type="party",
                resource_id=str(party_id),
                event=event,
                data={"party_id": str(party_id), **data},
            )
    except Exception as exc:
        # A dropped event is recovered by the membership refresh. Never retry
        # a committed launch just because the transport is offline.
        logger.warning("Party notification unavailable (%s)", type(exc).__name__)
