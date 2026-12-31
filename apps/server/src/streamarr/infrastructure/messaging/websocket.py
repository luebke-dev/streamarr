"""WebSocket service for real-time client connections with Redis Pub/Sub."""

import asyncio
import logging
import re
import time
import uuid as _uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, get_args
from uuid import UUID

from fastapi import WebSocket
from pydantic import ValidationError
from starlette.websockets import WebSocketDisconnect, WebSocketDisconnected

from streamarr.infrastructure.messaging.redis_event import (
    device_channel,
    get_redis_event_service,
)
from streamarr.infrastructure.observability.metrics import (
    record_websocket_connection_event,
    record_websocket_message,
    set_websocket_stats,
)
from streamarr.shared.remote_control import (
    MAX_PLAY_MEDIA_TITLE,
    MAX_PLAY_QUEUE_ITEMS,
    PLAYER_ACTIONS,
    DeviceSessionPlayCommand,
    DeviceSessionPlayQueueCreate,
    MusicQueueOptions,
    MusicQueueSnapshot,
    RemoteControlCommand,
    audiobook_chapter_id,
)

logger = logging.getLogger(__name__)


def _log_device_id(value: str | None) -> str:
    # Omit free-form IDs, including URLs, addresses and control characters.
    if isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", value):
        return value
    return "unknown"


SOCKET_PROTOCOL = "streamarr.v1"
SOCKET_CLOSED = (WebSocketDisconnect, WebSocketDisconnected)

_PERSONAL_CHANNELS = {"user", "download", "library"}
_CLIENT_CHANNELS = _PERSONAL_CHANNELS | {"episode", "media", "media_item", "movie", "show", "party", "transcode"}

# Type for device status update callback
DeviceStatusCallback = Callable[
    [str, str, dict[str, Any]], Any
]  # user_id, device_id, status_data

# Global callback for device status updates (set by ws.py)
_device_status_callback: DeviceStatusCallback | None = None


class RemoteControlError(ValueError):
    """Raised when a remote-control command cannot be accepted or delivered."""


def set_device_status_callback(callback: DeviceStatusCallback | None):
    """Set the callback for device status updates."""
    global _device_status_callback
    _device_status_callback = callback


def get_device_status_callback() -> DeviceStatusCallback | None:
    """Get the current device status callback."""
    return _device_status_callback


def _audio_handoff_state(message: dict[str, Any]) -> dict[str, Any]:
    """Keep the live chapter or queue only when valid for this heartbeat."""
    kind = message.get("media_type")
    if chapter := audiobook_chapter_id(kind, message.get("media_source_id")):
        return {"media_source_id": str(chapter)}
    if kind == "audio" and isinstance(queue := message.get("music_queue"), dict):
        try:
            snapshot = MusicQueueSnapshot.model_validate(queue)
            if state := snapshot.device_state(message.get("media_guid", "")):
                return {"queue_state": state}
        except ValueError:
            pass  # An invalid optional field must not discard the playback clock.
    return {}


class WebSocketConnection:
    """Represents a single WebSocket connection with its subscriptions."""

    def __init__(
        self, websocket: WebSocket, user_id: str, device_id: str | None = None
    ):
        self.websocket = websocket
        self.user_id = user_id
        self.device_id = device_id
        self.login_device: str | None = None
        self.subscriptions: set[str] = set()
        self._handlers: dict[str, Any] = {}
        self.connected_at = datetime.now(UTC)
        self.last_seen_at = self.connected_at
        # Stable per-connection id. Previously built from ``id(websocket)``,
        # which CPython can reuse after the websocket is GC'd — two live
        # connections could collide. A fresh uuid makes that impossible.
        self.connection_id: str = f"{user_id}:{_uuid.uuid4().hex}"
        self._playback_source: str | None = None

    def playback_source(self, instance: object) -> str:
        """Distinguish tabs within the authenticated device across reconnects."""
        if self._playback_source is None:
            self._playback_source = self.connection_id.rsplit(":", 1)[-1]
            if isinstance(instance, str) and len(instance) == 36:
                try:
                    tab = UUID(instance)
                except ValueError:
                    return self._playback_source
                if tab.version == 4:
                    self._playback_source = f"tab:{tab.hex}"
        return self._playback_source

    async def send_event(self, event: str, data: dict[str, Any]):
        """Send an event to this WebSocket connection."""
        message = {
            "event": event,
            "data": data,
            "timestamp": datetime.now(UTC).isoformat(),
        }
        try:
            await self.websocket.send_json(message)
        except SOCKET_CLOSED:
            raise
        except Exception as e:
            logger.warning("Failed to send to WebSocket %s: %s", self.user_id, e)
            raise

    def mark_seen(self):
        """Mark this connection as recently active."""
        self.last_seen_at = datetime.now(UTC)


class WebSocketManager:
    """
    Manages WebSocket connections and their subscriptions.

    Integrates with Redis Pub/Sub to receive events from any container
    and forward them to connected clients.
    """

    def __init__(self):
        self._connections: dict[str, WebSocketConnection] = {}
        self._lock = asyncio.Lock()
        self._redis_service = get_redis_event_service()
        self._last_sync_persist: dict[str, float] = {}  # party_id → monotonic timestamp
        # Redis drops a worker's command subscriptions when it dies. Mirror
        # those actual subscribers instead of keeping a second, persistent list.
        self._remote_sessions: dict[tuple[str, str], datetime] = {}
        self._presence_revision = 0
        self._presence_checked = datetime.now(UTC)
        self._presence_started = False

    async def connect(
        self,
        websocket: WebSocket,
        user_id: str,
        device_id: str | None = None,
    ) -> WebSocketConnection:
        """
        Accept a new WebSocket connection.

        Args:
            websocket: The FastAPI WebSocket
            user_id: The authenticated user's ID
            device_id: Optional device ID for status tracking

        Returns:
            The WebSocketConnection object
        """
        # Select only the public subprotocol. Never echo the credential.
        await websocket.accept(subprotocol=SOCKET_PROTOCOL)

        connection = WebSocketConnection(websocket, user_id, device_id)
        connection_id = connection.connection_id

        async with self._lock:
            self._connections[connection_id] = connection
            self._update_metrics_locked()

        record_websocket_connection_event("connect")
        try:
            await self.start_presence()
            if device_id:
                await self._subscribe_device_channel(connection)
            await connection.send_event(
                "connected",
                {"message": "WebSocket connection established", "connection_id": connection_id},
            )
            await self.subscribe(connection, "user", user_id)
            # A concurrent tab may still be negotiating and could fail.
            if device_id:
                await self._publish_presence(connection, online=True)
        except BaseException:
            # The route only receives a connection after these writes succeed.
            # Navigation or cancellation during the handshake must free it here.
            await self.disconnect(connection)
            raise
        logger.info("WebSocket connected: %s", connection_id)
        return connection

    async def _publish_presence(self, connection: WebSocketConnection, *, online: bool) -> None:
        if not connection.device_id:
            return
        try:
            await self._redis_service.publish_device_presence(
                device_id=connection.device_id,
                user_id=connection.user_id,
                online=online,
                connected_at=connection.connected_at.isoformat() if online else None,
            )
        except Exception as exc:
            logger.debug("Failed to announce device presence (%s)", type(exc).__name__)

    async def drain(self) -> None:
        """Close local sockets on shutdown, including peers that have already gone away."""
        async with self._lock:
            connections = list(self._connections.values())
        for connection in connections:
            try:
                await connection.websocket.close(code=1001)
            except Exception as exc:
                logger.debug("WebSocket close failed during shutdown (%s)", type(exc).__name__)
            await self.disconnect(connection)

    def _local_device(self, user_id: str, device_id: str | None) -> WebSocketConnection | None:
        """Find a socket for this account on the current API worker."""
        if device_id:
            for connection in self._connections.values():
                if connection.user_id == user_id and connection.device_id == device_id:
                    return connection
        return None

    async def disconnect(self, connection: WebSocketConnection):
        """
        Clean up a disconnected WebSocket.

        Args:
            connection: The connection to remove
        """
        connection_id = connection.connection_id

        async with self._lock:
            if self._connections.pop(connection_id, None) is None:
                # The receive loop and shutdown can observe the same disconnect.
                return
            still_connected = self._local_device(connection.user_id, connection.device_id)
            self._update_metrics_locked()

        # Stop local routing before awaiting network I/O. When another tab
        # still uses this channel the Redis subscriber stays attached.
        for channel in list(connection.subscriptions):
            try:
                await self._unsubscribe_from_channel(connection, channel)
            except Exception as exc:
                logger.warning("WebSocket unsubscribe failed (%s)", type(exc).__name__)
        if connection.device_id and not still_connected:
            await self._publish_presence(connection, online=False)

        logger.info("WebSocket disconnected: %s", connection_id)
        record_websocket_connection_event("disconnect")

    async def subscribe(
        self,
        connection: WebSocketConnection,
        resource_type: str,
        resource_id: str | UUID,
    ):
        """
        Subscribe a connection to a resource channel.

        Args:
            connection: The WebSocket connection
            resource_type: Type of resource (e.g., "episode")
            resource_id: ID of the resource
        """
        channel = f"{resource_type}:{resource_id}"

        if channel in connection.subscriptions:
            return

        async def handler(message: dict[str, Any]):
            """Handler for Redis messages - forwards to WebSocket."""
            try:
                if resource_type == "party":
                    # Membership and media access can change during an open socket.
                    data = message.get("data") or {}
                    kicked = (
                        message.get("event") == "party_member_kicked"
                        and data.get("kicked_user_id") == connection.user_id
                    )
                    if kicked or not await self._party_access(
                        connection.user_id, resource_id, media_id=data.get("media_id")
                    ):
                        await self._unsubscribe_from_channel(connection, channel)
                        await connection.send_event(
                            event="party_access_lost", data={"party_id": str(resource_id)}
                        )
                        return
                await connection.send_event(
                    event=message.get("event", "unknown"),
                    data=message.get("data", {}),
                )
                if (
                    channel == f"user:{connection.user_id}"
                    and message.get("event") == "device_revoked"
                    and connection.device_id
                    and message.get("data", {}).get("device_id") == connection.device_id
                ):
                    await connection.websocket.close(code=4003, reason="Device revoked")
            except Exception as e:
                # Connection probably closed, will be cleaned up
                logger.debug("Failed to forward message to WebSocket client: %s", e)

        connection._handlers[channel] = handler
        connection.subscriptions.add(channel)
        self._update_metrics_locked()

        await self._redis_service.subscribe(channel, handler)

        logger.debug("Connection %s subscribed to %s", connection.user_id, channel)

        # Confirm subscription to client
        await connection.send_event(
            "subscribed",
            {
                "channel": channel,
                "resource_type": resource_type,
                "resource_id": str(resource_id),
            },
        )

    async def unsubscribe(
        self,
        connection: WebSocketConnection,
        resource_type: str,
        resource_id: str | UUID,
    ):
        """
        Unsubscribe a connection from a resource channel.

        Args:
            connection: The WebSocket connection
            resource_type: Type of resource (e.g., "episode")
            resource_id: ID of the resource
        """
        channel = f"{resource_type}:{resource_id}"
        await self._unsubscribe_from_channel(connection, channel)

        # Confirm unsubscription to client
        await connection.send_event(
            "unsubscribed",
            {
                "channel": channel,
                "resource_type": resource_type,
                "resource_id": str(resource_id),
            },
        )

    async def _unsubscribe_from_channel(
        self,
        connection: WebSocketConnection,
        channel: str,
    ):
        """Internal method to unsubscribe from a channel."""
        if channel not in connection.subscriptions:
            return

        handler = connection._handlers.pop(channel, None)
        connection.subscriptions.discard(channel)

        if handler:
            await self._redis_service.unsubscribe(channel, handler)

        self._update_metrics_locked()
        logger.debug("Connection %s unsubscribed from %s", connection.user_id, channel)

    async def handle_message(self, connection: WebSocketConnection, message: dict[str, Any]):
        """Dispatch client messages without creating arbitrary metric labels."""
        connection.mark_seen()
        action = message.get("action") if isinstance(message, dict) else None
        handlers = {
            "subscribe": self._handle_subscription,
            "unsubscribe": self._handle_subscription,
            "ping": self._handle_ping,
            "device_status": self._handle_device_status,
            "remote_control": self._handle_remote_control,
            "party_sync": self._handle_party_sync,
            "party_member_update": self._handle_party_member_update,
            "party_request_sync": self._handle_party_request_sync,
        }
        handler = handlers.get(action) if isinstance(action, str) else None
        if handler is None:
            record_websocket_message("unknown")
            await connection.send_event("error", {"message": "Unknown action"})
            return
        record_websocket_message(action)
        await handler(connection, message)

    @staticmethod
    async def _handle_ping(connection: WebSocketConnection, _message: dict) -> None:
        await connection.send_event("pong", {"timestamp": datetime.now(UTC).isoformat()})

    async def _handle_subscription(self, connection: WebSocketConnection, message: dict) -> None:
        kind = message.get("resource_type")
        identifier = message.get("resource_id")
        if (
            not isinstance(kind, str) or not kind
            or not isinstance(identifier, (str, int, UUID)) or isinstance(identifier, bool) or not identifier
        ):
            await connection.send_event("error", {"message": "Missing resource_type or resource_id"})
            return
        if message["action"] == "unsubscribe":
            # The user channel is bound to the connection for its entire lifetime.
            if kind in _CLIENT_CHANNELS and kind != "user":
                await self.unsubscribe(connection, kind, identifier)
            return

        error = await self._subscription_error(connection.user_id, kind, identifier)
        if error:
            await connection.send_event("error", {"message": error})
            return
        await self.subscribe(connection, kind, identifier)

    async def _subscription_error(self, user_id, kind, identifier) -> str | None:
        if kind not in _CLIENT_CHANNELS:
            return f"Invalid resource_type: {kind}"
        if kind in _PERSONAL_CHANNELS and str(identifier) != str(user_id):
            name = "" if kind == "user" else f" {kind}"
            return f"Cannot subscribe to another user's{name} channel"
        if kind == "media_item" and not await self._can_read_item(user_id, identifier):
            return "Media item unavailable"
        if kind == "party" and not await self._is_party_member(user_id, identifier):
            return "Not a member of this watch party"
        return None

    async def broadcast_to_resource(
        self,
        resource_type: str,
        resource_id: str | UUID,
        event: str,
        data: dict[str, Any],
    ):
        """
        Broadcast an event to all subscribers of a resource.

        This publishes to Redis, which will then be received by all
        containers and forwarded to their connected clients.

        Args:
            resource_type: Type of resource (e.g., "episode")
            resource_id: ID of the resource
            event: Event name
            data: Event data
        """
        await self._redis_service.publish(
            channel=f"{resource_type}:{resource_id}",
            event=event,
            data=data,
        )

    async def _subscribe_device_channel(self, connection: WebSocketConnection):
        """Subscribe a connection to its directed-command channel.

        Commands published to ``device:{device_id}`` by other replicas are
        forwarded to this socket. Cleanup rides on the normal subscription
        teardown in ``disconnect``.
        """
        device_id = connection.device_id
        if not device_id:
            return
        channel = device_channel(connection.user_id, device_id)
        if channel in connection.subscriptions:
            return

        async def handler(message: dict[str, Any], _conn=connection):
            try:
                await _conn.send_event(
                    event=message.get("event", "remote_control"),
                    data=message.get("data", {}),
                )
            except Exception as e:
                logger.debug("Failed to forward device command to client: %s", e)

        connection._handlers[channel] = handler
        connection.subscriptions.add(channel)
        await self._redis_service.subscribe(channel, handler)

    async def start_presence(self) -> None:
        """Start watching the global ``ws:presence`` channel (idempotent)."""
        if self._presence_started:
            return
        self._presence_started = True
        try:
            await self._redis_service.subscribe("ws:presence", self._on_presence_event)
        except Exception as e:
            self._presence_started = False
            logger.debug("Failed to subscribe to ws:presence: %s", e)
        await self._reconcile_remote_presence()

    async def refresh_presence(self) -> None:
        """Recover missed Pub/Sub events, including an ungraceful worker exit."""
        while True:
            await asyncio.sleep(30)
            if self._presence_started:
                await self._reconcile_remote_presence()
            else:
                await self.start_presence()

    async def _reconcile_remote_presence(self) -> None:
        revision = self._presence_revision
        try:
            devices = await self._redis_service.listening_devices()
        except Exception as exc:
            logger.debug("Failed to refresh device presence (%s)", type(exc).__name__)
            return
        if revision != self._presence_revision:
            return  # A newer event arrived while the snapshot was in flight.
        now = datetime.now(UTC)
        self._presence_checked = now
        local = {(c.user_id, c.device_id) for c in self._connections.values()}
        self._remote_sessions = {
            key: self._remote_sessions.get(key, now) for key in devices if key not in local
        }

    async def _on_presence_event(self, message: dict[str, Any]) -> None:
        event = message.get("event")
        data = message.get("data") or {}
        device_id, user_id = data.get("device_id"), data.get("user_id")
        if not device_id or not user_id or event not in {"device_online", "device_offline"}:
            return

        key = (user_id, device_id)
        local = self._local_device(user_id, device_id)
        online = event == "device_online"
        if not online and not local:
            # An old socket can close after its replacement joined another worker.
            try:
                online = await self._redis_service.device_is_listening(*key)
            except Exception as exc:
                logger.debug("Failed to check command channel (%s)", type(exc).__name__)
                return
        self._presence_revision += 1
        if local or not online:
            self._remote_sessions.pop(key, None)
            return
        raw = data.get("connected_at")
        try:
            started = (
                datetime.fromisoformat(raw).astimezone(UTC) if isinstance(raw, str) else datetime.now(UTC)
            )
        except ValueError:
            started = datetime.now(UTC)
        self._remote_sessions.setdefault(key, started)

    def get_connected_device_ids_for_user(self, user_id: str) -> set[str]:
        """Return device_ids WebSocket-connected for a user across all replicas."""
        device_ids = {
            conn.device_id
            for conn in self._connections.values()
            if conn.user_id == user_id and conn.device_id
        }
        device_ids.update(device for owner, device in self._remote_sessions if owner == user_id)
        return device_ids

    def get_all_connected_device_ids(self) -> set[str]:
        """Return all device_ids with an active WebSocket across all replicas."""
        device_ids = {
            conn.device_id for conn in self._connections.values() if conn.device_id
        }
        device_ids.update(device for _, device in self._remote_sessions)
        return device_ids

    def get_online_user_ids(self) -> set[str]:
        """Return user_ids with at least one live WebSocket across all replicas."""
        users = {conn.user_id for conn in self._connections.values() if conn.user_id}
        users.update(owner for owner, _ in self._remote_sessions)
        return users

    def get_active_device_sessions(
        self,
        user_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Return live WebSocket-backed device session summaries (all replicas)."""
        sessions: dict[tuple[str, str], dict[str, Any]] = {}
        for conn in self._connections.values():
            if not conn.user_id or not conn.device_id:
                continue
            if user_id and conn.user_id != user_id:
                continue

            key = (conn.user_id, conn.device_id)
            existing = sessions.setdefault(
                key,
                {
                    "user_id": conn.user_id,
                    "device_id": conn.device_id,
                    "connection_count": 0,
                    "subscription_count": 0,
                    "connected_at": conn.connected_at,
                    "last_seen_at": conn.last_seen_at,
                },
            )
            existing["connection_count"] += 1
            existing["subscription_count"] += len(conn.subscriptions)
            existing["connected_at"] = min(existing["connected_at"], conn.connected_at)
            existing["last_seen_at"] = max(existing["last_seen_at"], conn.last_seen_at)

        for key, connected_at in self._remote_sessions.items():
            owner, device_id = key
            if key in sessions or (user_id and owner != user_id):
                continue
            sessions[key] = {
                "user_id": owner,
                "device_id": device_id,
                "connection_count": 1,
                "subscription_count": 0,
                "connected_at": connected_at,
                "last_seen_at": max(connected_at, self._presence_checked),
            }

        return sorted(
            sessions.values(),
            key=lambda item: item["last_seen_at"],
            reverse=True,
        )

    def get_connection_count(self) -> int:
        """Get the number of active connections."""
        return len(self._connections)

    def get_subscription_count(
        self, resource_type: str, resource_id: str | UUID
    ) -> int:
        """Get the number of subscriptions to a specific resource."""
        channel = f"{resource_type}:{resource_id}"
        count = 0
        for conn in self._connections.values():
            if channel in conn.subscriptions:
                count += 1
        return count

    def _update_metrics_locked(self) -> None:
        """Refresh WebSocket gauges. Caller should hold ``_lock`` for mutations."""
        subscriptions_by_type: dict[str, int] = {}
        for connection in self._connections.values():
            for channel in connection.subscriptions:
                resource_type = channel.split(":", 1)[0] if ":" in channel else channel
                subscriptions_by_type[resource_type] = (
                    subscriptions_by_type.get(resource_type, 0) + 1
                )

        set_websocket_stats(
            connections=len(self._connections),
            online_users=len(
                {conn.user_id for conn in self._connections.values() if conn.user_id}
            ),
            connected_devices=len(
                {conn.device_id for conn in self._connections.values() if conn.device_id}
            ),
            subscriptions_by_type=subscriptions_by_type,
        )

    async def _handle_device_status(
        self,
        connection: WebSocketConnection,
        message: dict[str, Any],
    ):
        """
        Handle device status updates from clients.

        Message format:
        {
            "action": "device_status",
            "device_id": "uuid",                    // Required: device identifier
            "is_playing": true,                     // Optional: playback state
            "media_type": "movie" | "episode",      // Optional: type of media
            "media_guid": "uuid",                   // Optional: media identifier
            "media_title": "Movie Title",           // Optional: cached title for display
            "position": 123,                        // Optional: playback position in seconds
            "duration": 7200                        // Optional: total duration in seconds
        }
        """
        device_id = connection.device_id

        if not device_id:
            await connection.send_event(
                "error",
                {
                    "message": "Missing device_id in status update",
                },
            )
            return

        # Extract status data
        status_data = {
            # Browser tabs share a device ID. Only use the server's own
            # connection nonce to identify the tab that owns playback.
            "_source": connection.playback_source(message.get("playback_instance")),
            "is_playing": message.get("is_playing", False),
            "media_type": message.get("media_type"),
            "media_guid": message.get("media_guid"),
            "media_title": message.get("media_title"),
            "position": message.get("position", 0),
            "duration": message.get("duration", 0),
        }

        info = message.get("client_info")
        if isinstance(info, dict):
            status_data["client_info"] = {
                k: v for k, v in info.items()
                if k in {"platform", "app_version", "browser"} and isinstance(v, str) and 0 < len(v) <= 64
            }

        volume = message.get("volume")
        if type(volume) in (float, int) and 0 <= volume <= 1:
            status_data["volume"] = volume

        status_data.update(_audio_handoff_state(message))

        # Call the registered callback to update device in database
        callback = get_device_status_callback()
        if callback:
            try:
                await callback(connection.user_id, device_id, status_data)
            except Exception as e:
                logger.error("Error in device status callback: %s", e)

        # Acknowledge the status update
        await connection.send_event(
            "device_status_ack",
            {
                "device_id": device_id,
                "timestamp": datetime.now(UTC).isoformat(),
            },
        )

    # Rate limit: max remote control commands per user per minute
    _RC_MAX_PER_MINUTE = 60
    _rc_counters: dict[str, list[float]] = {}

    def _check_rc_rate_limit(self, user_id: str) -> bool:
        """Return True if within rate limit, False if exceeded."""
        now = datetime.now(UTC).timestamp()
        window = now - 60
        key = str(user_id)
        timestamps = self._rc_counters.get(key, [])
        timestamps = [t for t in timestamps if t > window]
        if len(timestamps) >= self._RC_MAX_PER_MINUTE:
            self._rc_counters[key] = timestamps
            return False
        timestamps.append(now)
        self._rc_counters[key] = timestamps
        return True

    _VALID_RC_COMMANDS = frozenset(get_args(RemoteControlCommand))
    _VALID_MEDIA_TYPES = {"movie", "episode", "music", "game"}
    _VALID_BROWSE_ROUTES = {"home", "search", "item", "view", "library", "favorites"}
    _VALID_PLAY_COMMANDS = frozenset(get_args(DeviceSessionPlayCommand))

    def _sanitize_remote_control_payload(
        self,
        command: str,
        payload: dict[str, Any] | None,
    ) -> dict[str, Any]:
        """Validate and normalize a remote-control command payload."""
        payload = payload or {}

        if model := PLAYER_ACTIONS.get(command):
            try:
                return model.model_validate(payload).model_dump(mode="json", exclude_none=True)
            except ValidationError as exc:
                raise RemoteControlError("Invalid player options") from exc
        if command in {"play", "play_media"}:
            return self._play_payload(command, payload)
        if command == "play_command":
            return self._playlist_payload(payload)
        if command == "play_queue":
            try:
                return DeviceSessionPlayQueueCreate.model_validate(payload).wire_payload()
            except ValidationError as exc:
                raise RemoteControlError("Invalid playback queue") from exc
        if command == "message":
            return self._message_payload(payload)
        if command == "browse":
            return self._browse_payload(payload)
        return self._transport_payload(command, payload)

    @staticmethod
    def _transport_payload(command: str, payload: dict[str, Any]) -> dict[str, Any]:
        if command in {"seek", "volume"}:
            key = "position" if command == "seek" else "level"
            value = payload.get(key)
            if not isinstance(value, (int, float)):
                raise RemoteControlError(f"{command.capitalize()} command requires numeric '{key}' in payload")
            return {key: max(value, 0) if command == "seek" else max(0.0, min(float(value), 1.0))}
        if command in {"skip_forward", "skip_backward"}:
            seconds = payload.get("seconds", 10)
            return {"seconds": seconds if isinstance(seconds, (int, float)) and seconds > 0 else 10}
        return {}

    def _play_payload(self, command: str, payload: dict[str, Any]) -> dict[str, Any]:
        sanitized_payload: dict[str, Any] = {}
        media_type = payload.get("media_type")
        if media_type and media_type not in self._VALID_MEDIA_TYPES:
            raise RemoteControlError(f"Invalid media_type: {media_type}")
        sanitized_payload["media_type"] = media_type
        sanitized_payload["media_guid"] = payload.get("media_guid")
        sanitized_payload["media_title"] = str(payload.get("media_title", ""))[:MAX_PLAY_MEDIA_TITLE]
        if payload.get("file_guid"):
            sanitized_payload["file_guid"] = payload["file_guid"]

        if command == "play_media" and not sanitized_payload["media_guid"]:
            raise RemoteControlError(
                "play_media command requires 'media_guid' in payload"
            )
        return sanitized_payload

    @staticmethod
    def _audio_queue_options(payload, result):
        result["media_type"] = "audio"
        try:
            if payload.get("music") is not None:
                options = MusicQueueOptions.model_validate(payload["music"])
                options.validate_order(len(result["item_ids"]))
                result["music"] = options.model_dump(mode="json", exclude_defaults=True)
        except ValueError as exc:
            raise RemoteControlError("Invalid music options") from exc
        if result["play_command"] == "play_now" and payload.get("replace_media_id") is not None:
            try:
                result["replace_media_id"] = str(UUID(str(payload["replace_media_id"])))
            except ValueError as exc:
                raise RemoteControlError("Invalid replace_media_id") from exc

    def _playlist_payload(self, payload: dict[str, Any]) -> dict[str, Any]:
        sanitized_payload: dict[str, Any] = {}
        item_ids = payload.get("item_ids")
        if not isinstance(item_ids, list) or not item_ids:
            raise RemoteControlError(
                "play_command requires non-empty 'item_ids' in payload"
            )
        sanitized_payload["item_ids"] = [
            str(item_id) for item_id in item_ids[:MAX_PLAY_QUEUE_ITEMS] if item_id
        ]
        if not sanitized_payload["item_ids"]:
            raise RemoteControlError(
                "play_command requires non-empty 'item_ids' in payload"
            )
        play_command = payload.get("play_command") or "play_now"
        if play_command not in self._VALID_PLAY_COMMANDS:
            raise RemoteControlError(f"Invalid play_command: {play_command}")
        sanitized_payload["play_command"] = play_command
        if payload.get("media_type") == "audio":
            self._audio_queue_options(payload, sanitized_payload)
        start_index = payload.get("start_index")
        if isinstance(start_index, int):
            if start_index < 0 or start_index >= len(sanitized_payload["item_ids"]):
                raise RemoteControlError("start_index is outside the item list")
            sanitized_payload["start_index"] = start_index
        self._add_playback_options(payload, sanitized_payload)
        return sanitized_payload

    def _message_payload(self, payload: dict[str, Any]) -> dict[str, Any]:
        sanitized_payload: dict[str, Any] = {}
        text = payload.get("text") or payload.get("message")
        if not isinstance(text, str) or not text.strip():
            raise RemoteControlError(
                "Message command requires non-empty 'text' in payload"
            )
        sanitized_payload["text"] = text.strip()[:500]
        title = payload.get("title")
        if isinstance(title, str) and title.strip():
            sanitized_payload["title"] = title.strip()[:100]
        timeout_seconds = payload.get("timeout_seconds")
        if isinstance(timeout_seconds, (int, float)) and timeout_seconds > 0:
            sanitized_payload["timeout_seconds"] = min(float(timeout_seconds), 300.0)
        return sanitized_payload

    def _browse_payload(self, payload: dict[str, Any]) -> dict[str, Any]:
        sanitized_payload: dict[str, Any] = {}
        route = payload.get("route") or payload.get("target")
        if route not in self._VALID_BROWSE_ROUTES:
            raise RemoteControlError(
                "Browse command requires valid 'route' in payload"
            )
        sanitized_payload["route"] = route
        media_type = payload.get("media_type")
        if media_type:
            sanitized_payload["media_type"] = str(media_type)[:50]
        for key in ("item_guid", "view_guid"):
            value = payload.get(key)
            if value:
                sanitized_payload[key] = str(value)
        query = payload.get("query")
        if isinstance(query, str) and query.strip():
            sanitized_payload["query"] = query.strip()[:200]
        return sanitized_payload

    @staticmethod
    def _add_playback_options(payload: dict[str, Any], sanitized_payload: dict[str, Any]) -> None:
        start_position_seconds = payload.get("start_position_seconds")
        if isinstance(start_position_seconds, (int, float)):
            sanitized_payload["start_position_seconds"] = max(
                0, int(start_position_seconds)
            )
        start_position_ticks = payload.get("start_position_ticks")
        if isinstance(start_position_ticks, int) and start_position_ticks >= 0:
            sanitized_payload["start_position_ticks"] = start_position_ticks
        media_source_id = payload.get("media_source_id")
        if media_source_id:
            sanitized_payload["media_source_id"] = str(media_source_id)[:255]
        for key in ("audio_stream_index", "subtitle_stream_index"):
            value = payload.get(key)
            if isinstance(value, int) and value >= 0:
                sanitized_payload[key] = value

    async def send_remote_control_command(
        self,
        *,
        user_id: str,
        target_device_id: str,
        command: str,
        payload: dict[str, Any] | None = None,
        from_device_id: str | None = None,
        actor_user_id: str | None = None,
        source_device_id: str | None = None,
        source_channel: str = "unknown",
    ) -> dict[str, Any]:
        """Log each dispatch once. The caller-supplied reply address is not proof of origin."""
        if command not in self._VALID_RC_COMMANDS:
            raise RemoteControlError(f"Invalid command: {command}")

        outcome = "failed"
        try:
            result = await self._deliver_remote_control_command(
                user_id, target_device_id, command, payload, from_device_id, actor_user_id
            )
            outcome = "sent"
            return result
        finally:
            fields = {
                "user_id": user_id,
                "actor_user_id": actor_user_id or user_id,
                "command": command,
                "source_device_id": _log_device_id(source_device_id),
                "target_device_id": _log_device_id(target_device_id),
                "source_channel": source_channel,
                "status": outcome,
            }
            logger.log(
                logging.INFO if outcome == "sent" else logging.WARNING,
                "Remote control: at=%(time_utc)s user=%(user_id)s actor=%(actor_user_id)s cmd=%(command)s "
                "from=%(source_device_id)s to=%(target_device_id)s via=%(source_channel)s status=%(status)s",
                {**fields, "time_utc": datetime.now(UTC).isoformat()},
                extra=fields,
            )

    async def _deliver_remote_control_command(
        self,
        user_id: str,
        target_device_id: str,
        command: str,
        payload: dict[str, Any] | None,
        from_device_id: str | None,
        actor_user_id: str | None,
    ) -> dict[str, Any]:
        if not self._check_rc_rate_limit(actor_user_id or user_id):
            raise RemoteControlError("Rate limit exceeded. Try again later.")

        sanitized_payload = self._sanitize_remote_control_payload(command, payload)

        now = datetime.now(UTC).isoformat()
        envelope = {
            "command": command,
            "payload": sanitized_payload,
            "from_device_id": from_device_id,
            "from_user_id": actor_user_id or user_id,
            "timestamp": now,
        }

        # Only the trusted device API can target a different account. Never take
        # this flag from a client message or from the command payload.
        if actor_user_id and actor_user_id != user_id and command in {"message","pause","resume","stop"}:
            envelope["admin_control"] = True
        # Fast path: the target socket lives on this replica — deliver directly.
        async with self._lock:
            target_connection = self._local_device(user_id, target_device_id)

        if target_connection is not None:
            try:
                await target_connection.send_event("remote_control", envelope)
            except SOCKET_CLOSED as exc:
                await self.disconnect(target_connection)
                raise RemoteControlError("Target device not connected") from exc
            except Exception as e:
                logger.error("Error forwarding remote control command (%s)", type(e).__name__)
                raise RemoteControlError(
                    "Failed to send command to target device"
                ) from e
        else:
            try:
                subscribers = await self._redis_service.publish_device_command(
                    target_device_id, envelope, user_id=user_id
                )
            except Exception as exc:
                logger.error("Error routing remote control command (%s)", type(exc).__name__)
                raise RemoteControlError("Failed to send command to target device") from exc
            if not subscribers:
                raise RemoteControlError("Target device not connected")

        return {
            "target_device_id": target_device_id,
            "command": command,
            "status": "sent",
            "timestamp": now,
        }

    async def _handle_remote_control(
        self,
        connection: WebSocketConnection,
        message: dict[str, Any],
    ):
        """
        Handle remote control commands from clients.

        Forwards commands to another device owned by the same user.
        """
        target_device_id = message.get("target_device_id")
        command = message.get("command")
        payload = message.get("payload") or {}

        # Validate required fields
        if not target_device_id or not command:
            await connection.send_event("error", {
                "message": "Missing target_device_id or command",
            })
            return

        if command not in self._VALID_RC_COMMANDS:
            await connection.send_event("error", {
                "message": f"Invalid command: {command}",
            })
            return

        try:
            result = await self.send_remote_control_command(
                user_id=connection.user_id,
                target_device_id=target_device_id,
                command=command,
                payload=payload,
                from_device_id=connection.device_id,
                actor_user_id=connection.user_id,
                source_device_id=connection.login_device,
                source_channel="websocket",
            )
        except RemoteControlError as e:
            await connection.send_event("remote_control_error", {
                "message": str(e),
                "target_device_id": target_device_id,
            })
            return

        await connection.send_event("remote_control_ack", result)


    @staticmethod
    async def _can_read_item(user_id: str, identifier: str | UUID) -> bool:
        from fastapi import HTTPException

        from streamarr.core.database import sessionmanager
        from streamarr.modules.media.services.media_access import get_visible_media_item
        from streamarr.modules.users.models.user import User
        from streamarr.modules.users.services.permission import PermissionService

        try:
            item_guid, user_guid = UUID(str(identifier)), UUID(str(user_id))
        except ValueError:
            return False
        async with sessionmanager.session() as db:
            user = await db.get(User, user_guid)
            if not user or not user.is_active:
                return False
            permissions = await PermissionService(db).resolve_user_permissions(user_guid)
            try:
                await get_visible_media_item(db, item_guid, user, permissions)
            except HTTPException:
                return False
            return True

    @staticmethod
    async def _party_access(
        user_id: str, party_id: str | UUID, *, control: bool = False, media_id: str | None = None
    ) -> bool:
        from streamarr.core.database import sessionmanager
        from streamarr.modules.watchparty.services.access import may_participate

        try:
            async with sessionmanager.session() as db:
                return await may_participate(
                    db, UUID(str(user_id)), UUID(str(party_id)),
                    control=control, media_id=UUID(str(media_id)) if media_id is not None else None,
                )
        except (ValueError, TypeError):
            return False
        except Exception:
            logger.exception("Could not verify watch party access")
            return False

    async def _is_party_member(self, user_id: str, party_id: str | UUID) -> bool:
        return await self._party_access(user_id, party_id)

    async def _can_control_party(self, user_id: str, party_id: str | UUID) -> bool:
        return await self._party_access(user_id, party_id, control=True)

    async def _handle_party_sync(
        self,
        connection: WebSocketConnection,
        message: dict[str, Any],
    ):
        """
        Handle watch party playback synchronization.

        Message format:
        {
            "action": "party_sync",
            "party_id": "uuid",          // Required: watch party identifier
            "current_time": 123.45,      // Required: playback position in seconds
            "is_playing": true,          // Required: playback state
            "playback_rate": 1.0         // Optional: playback speed
        }

        This broadcasts the sync event to all members of the watch party.
        """
        party_id = message.get("party_id")
        current_time = message.get("current_time")
        is_playing = message.get("is_playing")
        playback_rate = message.get("playback_rate", 1.0)

        if not party_id or current_time is None or is_playing is None:
            await connection.send_event(
                "error",
                {
                    "message": "Missing party_id, current_time, or is_playing",
                },
            )
            return

        # party_sync seizes playback control (it broadcasts a seek/pause AND
        # persists it to the WatchParty row), so it must enforce the same
        # host-only/allow_control gate as the REST sync endpoint rather than a
        # bare membership check.
        if not await self._can_control_party(connection.user_id, party_id):
            await connection.send_event(
                "error",
                {"message": "Only the host can control playback"},
            )
            return

        # Broadcast sync to all party members
        await self.broadcast_to_resource(
            resource_type="party",
            resource_id=party_id,
            event="party_sync",
            data={
                "party_id": party_id,
                "current_time": current_time,
                "is_playing": is_playing,
                "playback_rate": playback_rate,
                "from_user_id": connection.user_id,
                "timestamp": datetime.now(UTC).isoformat(),
            },
        )

        logger.debug(
            "Watch party %s sync: position=%ss, playing=%s, from user=%s",
            party_id, current_time, is_playing, connection.user_id,
        )

        # Persist sync state to DB (throttled: every 10s or on pause)
        now = time.monotonic()
        last_write = self._last_sync_persist.get(party_id, 0)
        should_persist = (now - last_write > 10) or not is_playing

        if should_persist:
            self._last_sync_persist[party_id] = now
            try:
                from streamarr.core.database import sessionmanager
                from streamarr.modules.watchparty.models.party import WatchParty

                async with sessionmanager.session() as db:
                    from sqlalchemy import select

                    stmt = select(WatchParty).where(
                        WatchParty.guid == UUID(party_id),
                        WatchParty.is_active,
                    )
                    result = await db.execute(stmt)
                    session = result.scalar_one_or_none()
                    if session:
                        session.current_time = current_time
                        session.is_playing = is_playing
                        session.playback_rate = playback_rate
                        session.last_sync_at = datetime.now(UTC)
                        await db.commit()
            except Exception:
                logger.warning(
                    "Failed to persist watch party sync to DB for %s", party_id
                )

    async def _handle_party_member_update(
        self,
        connection: WebSocketConnection,
        message: dict[str, Any],
    ):
        """
        Handle watch party member status updates.

        Message format:
        {
            "action": "party_member_update",
            "party_id": "uuid",          // Required: watch party identifier
            "last_position": 123.45,     // Optional: current position
            "is_connected": true         // Optional: connection status
        }

        This broadcasts member updates to all party members.
        """
        party_id = message.get("party_id")
        last_position = message.get("last_position")
        is_connected = message.get("is_connected", True)

        if not party_id:
            await connection.send_event(
                "error",
                {
                    "message": "Missing party_id",
                },
            )
            return

        if not await self._is_party_member(connection.user_id, party_id):
            await connection.send_event(
                "error",
                {"message": "Not a member of this watch party"},
            )
            return

        # Broadcast member update to all party members
        await self.broadcast_to_resource(
            resource_type="party",
            resource_id=party_id,
            event="party_member_update",
            data={
                "party_id": party_id,
                "user_id": connection.user_id,
                "last_position": last_position,
                "is_connected": is_connected,
                "timestamp": datetime.now(UTC).isoformat(),
            },
        )

        logger.debug(
            "Watch party %s member update: user=%s, position=%s, connected=%s",
            party_id, connection.user_id, last_position, is_connected,
        )

    async def _handle_party_request_sync(
        self,
        connection: WebSocketConnection,
        message: dict[str, Any],
    ):
        """
        Handle a late joiner requesting the current playback state.

        Broadcasts a sync_requested event so the host can respond
        with its current player state.
        """
        party_id = message.get("party_id")

        if not party_id:
            await connection.send_event(
                "error",
                {"message": "Missing party_id"},
            )
            return

        if not await self._is_party_member(connection.user_id, party_id):
            await connection.send_event(
                "error",
                {"message": "Not a member of this watch party"},
            )
            return

        await self.broadcast_to_resource(
            resource_type="party",
            resource_id=party_id,
            event="party_sync_requested",
            data={
                "party_id": party_id,
                "requesting_user_id": connection.user_id,
                "timestamp": datetime.now(UTC).isoformat(),
            },
        )

        logger.debug(
            "Watch party %s sync requested by user=%s",
            party_id, connection.user_id,
        )


# Global singleton instance
_websocket_manager: WebSocketManager | None = None


def get_websocket_manager() -> WebSocketManager:
    """Get the global WebSocket manager instance."""
    global _websocket_manager
    if _websocket_manager is None:
        _websocket_manager = WebSocketManager()
    return _websocket_manager
