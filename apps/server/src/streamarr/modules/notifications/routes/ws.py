"""WebSocket API endpoint for real-time updates."""

import logging
from contextlib import aclosing
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    WebSocket,
    WebSocketException,
)

from streamarr.core.database import get_db_session
from streamarr.infrastructure.messaging.websocket import (
    SOCKET_CLOSED,
    SOCKET_PROTOCOL,
    get_websocket_manager,
    set_device_status_callback,
)
from streamarr.modules.admin.services.admin_playbacks import (
    playback_changed,
    report_player,
)
from streamarr.modules.auth.security.dependencies import (
    enforce_user_policy,
    resolve_verified_user,
)
from streamarr.modules.auth.security.jwt_handler import jwt_handler
from streamarr.modules.devices.models.device import Device
from streamarr.modules.gaming.services.game_push import media_changed
from streamarr.modules.integrations.services.tokens import ACCESS_PREFIX
from streamarr.modules.notifications.services.client_events import stream_changes

logger = logging.getLogger(__name__)

router = APIRouter(tags=["websocket"])


async def _websocket_identity(websocket, payload, device_id):
    """Check policy once and release the DB session before the receive loop."""
    from sqlalchemy import select

    bound_id = payload.get("device_id")
    if bound_id and device_id and device_id != bound_id:
        raise HTTPException(403, "Device mismatch")
    async with aclosing(get_db_session()) as sessions:
        db = await anext(sessions)
        user = await resolve_verified_user(payload, db)
        if not user:
            raise HTTPException(403, "User not found or inactive")
        await enforce_user_policy(user, db, websocket)
        # Bound devices were already checked against their session generation.
        # Legacy tokens may only track an active device belonging to this user.
        if device_id and not bound_id:
            result = await db.execute(
                select(Device.device_id).where(
                    Device.user_id == UUID(payload["sub"]),
                    Device.device_id == device_id,
                    Device.is_active.is_(True),
                )
            )
            bound_id = result.scalar_one_or_none()
        return user.is_superuser, bound_id


def _update_client_info(device: Device, status_data: dict) -> None:
    client_info = status_data.get("client_info") or {}
    if client_info.get("platform"):
        device.platform = client_info["platform"]
    if client_info.get("browser"):
        device.browser = client_info["browser"]
    info = device.device_info or {}
    changes = dict(client_info)
    changes["media_source_id"] = status_data.get("media_source_id")
    if "volume" in status_data:
        changes["playback_volume"] = status_data["volume"]
    if "queue_state" in status_data:
        changes["queue_state"] = status_data["queue_state"]
        # Rank queues by their own clock. A later sign-in, video or heartbeat
        # from an old device must not take precedence over a new music queue.
        changes["queue_saved_at"] = datetime.now(UTC).isoformat()
    if any(info.get(k) != v for k, v in changes.items()):
        device.device_info = {**info, **changes}


def _playback_report(device, media, status, now):
    """Resolve competing tabs under the device row lock on any API replica."""
    source = status.get("_source")
    current = (device.device_info or {}).get("playback_clock")
    clock = current if isinstance(current, dict) else {}
    playing = bool(status.get("is_playing", False))
    owner = clock.get("source")
    if source and owner and owner != source and device.playback_updated_at:
        # Each live player sends a heartbeat every five seconds. Do not let
        # another tab's idle report end it, even while the player is paused.
        # A new play can supersede a pause. Abandoned owners expire.
        updated = device.playback_updated_at
        if updated.tzinfo is None:
            updated = updated.replace(tzinfo=UTC)
        fresh = (now - updated).total_seconds() < 15
        if fresh and (not playing or device.is_playing):
            return None

    if (
        not playing
        and media
        and status.get("media_type") in {"movie", "episode"}
        and not status.get("position")
        and not (
            device.current_media_guid == media
            and (
                device.is_playing or clock.get("seconds") or clock.get("since") or owner
            )
        )
    ):
        # Legacy web players also announce a loaded, autoplay-blocked video
        # every five seconds. A real pause, even after seeking to zero, stays.
        return None, {"client_info": status.get("client_info")}
    return media, status


async def update_device_status(
    user_id: str, device_id: str, status_data: dict[str, Any]
):
    """Update device playback state in the database.

    Called by the WebSocket manager once per ``device_status`` message —
    that's once every few seconds during playback per active device. We
    lock the device while updating its queue and playback clock.
    """
    from sqlalchemy import select

    # Resolve media_guid up-front; the WS payload may omit it or send
    # a string we must coerce.
    media_guid_value: UUID | None = None
    raw_media_guid = status_data.get("media_guid")
    if raw_media_guid:
        try:
            media_guid_value = (
                UUID(raw_media_guid)
                if isinstance(raw_media_guid, str)
                else raw_media_guid
            )
        except (ValueError, TypeError):
            media_guid_value = None

    async for db in get_db_session():
        try:
            device = await db.scalar(
                select(Device)
                .where(
                    Device.user_id == UUID(user_id),
                    Device.device_id == device_id,
                    Device.is_active.is_(True),
                )
                .with_for_update()
            )
            if not device:
                return
            now = datetime.now(UTC)
            report = _playback_report(device, media_guid_value, status_data, now)
            if report is None:
                return
            media_guid_value, status_data = report
            changed = report_player(
                db,
                device,
                media_guid_value,
                bool(status_data.get("is_playing")),
                now,
                media_type=status_data.get("media_type"),
                title=status_data.get("media_title"),
                position=status_data.get("position", 0),
                duration=status_data.get("duration", 0),
                source=status_data.get("_source"),
            )
            _update_client_info(device, status_data)
            await db.commit()
        except Exception as e:
            logger.error("Error updating device status: %s", e)
            await db.rollback()
            return
        if changed:
            await playback_changed()
        # The user channel is authenticated, private and shared across replicas.
        await get_websocket_manager().broadcast_to_resource(
            "user",
            user_id,
            "device_playback",
            {
                "device_id": device_id,
                "media_guid": str(media_guid_value) if media_guid_value else None,
                "media_type": status_data.get("media_type"),
                "media_title": status_data.get("media_title"),
                "is_playing": status_data.get("is_playing", False),
                "position_seconds": status_data.get("position", 0),
                "duration_seconds": status_data.get("duration", 0),
                "volume": status_data.get("volume"),
                "queue_changed": "queue_state" in status_data,
                "updated_at": now.isoformat(),
            },
        )
        await media_changed(
            user_id,
            device_id,
            media_guid_value,
            status_data.get("media_type"),
            status_data.get("is_playing"),
        )
        break


# Register the callback on module load
set_device_status_callback(update_device_status)


async def _receive_messages(manager, connection, websocket: WebSocket) -> None:
    while True:
        try:
            data = await websocket.receive_json()
        except ValueError as exc:
            await connection.send_event("error", {"message": f"Invalid JSON: {exc}"})
            continue
        await manager.handle_message(connection, data)


def _socket_credential(websocket: WebSocket) -> str:
    """Browsers cannot set Authorization on a WebSocket handshake."""
    scheme, _, bearer = websocket.headers.get("authorization", "").partition(" ")
    if scheme.lower() == "bearer" and bearer.startswith(ACCESS_PREFIX):
        return bearer
    protocols = websocket.scope.get("subprotocols", [])
    if len(protocols) == 2 and protocols[0] == SOCKET_PROTOCOL:
        prefix, separator, token = protocols[1].partition(".")
        if prefix == "auth" and separator and token:
            return token
    raise WebSocketException(code=1008, reason="Authentication required")


@router.websocket("/ws")
async def websocket_endpoint(
    websocket: WebSocket,
    token: str = Depends(_socket_credential),
    device_id: str | None = None,
):
    """
    WebSocket endpoint for real-time updates.

    Connect to /api/ws with the optional device_id and offer the streamarr.v1
    and auth.<access token> subprotocols. Only streamarr.v1 is selected.

    After connecting, send JSON messages to subscribe/unsubscribe:

    Subscribe to episode updates:
    {
        "action": "subscribe",
        "resource_type": "episode",
        "resource_id": "<episode_uuid>"
    }

    Unsubscribe:
    {
        "action": "unsubscribe",
        "resource_type": "episode",
        "resource_id": "<episode_uuid>"
    }

    Keep-alive ping:
    {"action": "ping"}

    Device status update (send every few seconds during playback):
    {
        "action": "device_status",
        "device_id": "<device_uuid>",
        "is_playing": true,
        "media_type": "movie" | "episode",
        "media_guid": "<media_uuid>",
        "media_title": "Movie Title",
        "position": 123,
        "duration": 7200
    }

    Events you may receive:
    - connected: Initial connection confirmation
    - subscribed: Subscription confirmation
    - unsubscribed: Unsubscription confirmation
    - releases_updated: New releases found for an episode
    - pong: Response to ping
    - device_status_ack: Acknowledgment of device status update
    - error: Error message
    - heartbeat: Periodic keep-alive from server
    """
    if token.startswith(ACCESS_PREFIX):
        # A connected app can observe changes, never act as a device or join
        # the user's interactive (possibly administrative) channels.
        await stream_changes(websocket, token)
        return
    # Validate token
    payload = jwt_handler.verify_token(token)
    if not payload or payload.get("type") != "access":
        await websocket.close(code=4001, reason="Invalid or expired token")
        return

    user_id = payload.get("sub")
    if not user_id:
        await websocket.close(code=4001, reason="Invalid token payload")
        return

    try:
        admin, verified_device_id = await _websocket_identity(
            websocket, payload, device_id
        )
    except HTTPException as exc:
        await websocket.close(
            code=4003 if exc.status_code == 403 else 1013, reason=exc.detail
        )
        return

    await _run_device_socket(
        websocket,
        user_id,
        verified_device_id,
        admin,
        login_device=payload.get("device_id"),
    )


async def _run_device_socket(
    websocket: WebSocket,
    user_id: str,
    verified_device_id: str | None,
    admin: bool,
    *,
    login_device: str | None = None,
) -> None:
    """Track only verified app connections in the interactive device registry."""
    manager = get_websocket_manager()
    connection = None
    try:
        connection = await manager.connect(websocket, user_id, verified_device_id)
        # Older unbound clients can supply a routing ID, but cannot prove who sent a command.
        connection.login_device = login_device
        if admin:
            await manager.subscribe(connection, "admin", "playbacks")
        await _receive_messages(manager, connection, websocket)
    except SOCKET_CLOSED:
        logger.info("WebSocket client disconnected: %s", user_id)
    except Exception as e:
        logger.error("WebSocket error for %s: %s", user_id, e)
    finally:
        if connection is not None:
            await manager.disconnect(connection)
            if verified_device_id:
                await playback_changed()
                if verified_device_id not in manager.get_connected_device_ids_for_user(
                    user_id
                ):
                    await media_changed(user_id, verified_device_id)
