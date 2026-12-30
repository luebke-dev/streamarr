"""Redis Pub/Sub event service for real-time event distribution across containers."""

import asyncio
import json
import logging
from collections.abc import Callable, Coroutine
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import redis.asyncio as redis

from streamarr.infrastructure.cache.redis_client import get_redis

logger = logging.getLogger(__name__)

# Redis channel prefix for pub/sub
CHANNEL_PREFIX = "streamarr:events:"
_DEVICE_CHANNEL = "device:"


def device_channel(user_id: str, device_id: str) -> str:
    """Route only to the authenticated owner, including on shared clients."""
    return f"{_DEVICE_CHANNEL}{user_id}:{device_id}"


class RedisEventService:
    """
    Manages Redis Pub/Sub for event distribution across multiple containers.

    This allows events to be published from any container (including workers)
    and received by all connected WebSocket clients regardless of which
    container they're connected to.
    """

    def __init__(self):
        self._redis: redis.Redis | None = None
        self._pubsub: redis.client.PubSub | None = None
        self._subscriber_task: asyncio.Task | None = None
        self._handlers: dict[str, list[Callable[[dict[str, Any]], Coroutine]]] = {}
        self._lock = asyncio.Lock()
        self._running = False

    async def _get_redis(self) -> redis.Redis:
        # PubSub reserves a connection until stop(). Do not cache the shared
        # publishing client across event loops or close it on unsubscribe.
        return self._redis if self._redis is not None else await get_redis()

    def _get_channel_name(self, channel: str) -> str:
        """Get the full Redis channel name with prefix."""
        return f"{CHANNEL_PREFIX}{channel}"

    async def publish(
        self,
        channel: str,
        event: str,
        data: dict[str, Any],
    ) -> int:
        """
        Publish an event to a channel.

        Args:
            channel: The channel to publish to (e.g., "episode:uuid")
            event: The event type (e.g., "releases_updated")
            data: The event data

        Returns:
            Number of subscribers that received the message
        """
        r = await self._get_redis()

        message = {
            "event": event,
            "data": data,
            "timestamp": datetime.now(UTC).isoformat(),
        }

        full_channel = self._get_channel_name(channel)
        count = await r.publish(full_channel, json.dumps(message))

        logger.debug("Published '%s' to %s, %s subscribers", event, full_channel, count)
        return count

    async def publish_episode_releases_updated(
        self,
        episode_id: UUID,
        releases_count: int,
        total_found: int,
        message: str | None = None,
    ):
        """
        Publish that releases for an episode have been updated.

        This is a convenience method for the common use case.
        """
        await self.publish(
            channel=f"episode:{episode_id}",
            event="releases_updated",
            data={
                "episode_id": str(episode_id),
                "releases_count": releases_count,
                "total_found": total_found,
                "message": message,
            },
        )

    async def publish_movie_releases_updated(
        self,
        movie_id: UUID,
        releases_count: int,
        total_found: int,
        message: str | None = None,
    ):
        """
        Publish that releases for a movie have been updated.

        This is a convenience method for movie release notifications.
        """
        await self.publish(
            channel=f"movie:{movie_id}",
            event="releases_updated",
            data={
                "movie_id": str(movie_id),
                "releases_count": releases_count,
                "total_found": total_found,
                "message": message,
            },
        )

    async def publish_media_item_updated(
        self,
        media_item_id: UUID,
        update_type: str,
        data: dict[str, Any],
    ):
        """
        Publish that a media item has been updated.

        Args:
            media_item_id: The GUID of the media item
            update_type: Type of update (e.g., "releases_updated", "files_updated")
            data: Additional data about the update
        """
        await self.publish(
            channel=f"media_item:{media_item_id}",
            event=update_type,
            data={
                "media_item_id": str(media_item_id),
                **data,
            },
        )

    async def listening_devices(self) -> set[tuple[str, str]]:
        """Snapshot active command channels, including after a worker restart."""
        redis_client = await self._get_redis()
        prefix = self._get_channel_name(_DEVICE_CHANNEL)
        devices = set()
        for value in await redis_client.pubsub_channels(prefix + "*"):
            channel = value.decode() if isinstance(value, bytes) else value
            owner, _, device = channel.removeprefix(prefix).partition(":")
            if owner and device:
                devices.add((owner, device))
        return devices

    async def device_is_listening(self, user_id: str, device_id: str) -> bool:
        """Another worker can still own a socket after a local tab closes."""
        redis_client = await self._get_redis()
        channel = self._get_channel_name(device_channel(user_id, device_id))
        return (await redis_client.pubsub_numsub(channel))[0][1] > 0

    async def publish_device_command(
        self,
        device_id: str,
        envelope: dict[str, Any],
        *,
        user_id: str,
    ) -> int:
        """Return the number of workers listening on this account's device channel."""
        return await self.publish(
            channel=device_channel(user_id, device_id),
            event="remote_control",
            data=envelope,
        )

    async def publish_device_presence(
        self,
        *,
        device_id: str,
        user_id: str,
        online: bool,
        connected_at: str | None = None,
    ) -> int:
        """Broadcast a device connect/disconnect so every replica's presence
        mirror stays consistent across processes."""
        await self.publish(
            channel=f"user:{user_id}",
            event="devices_changed",
            data={"device_id": device_id, "action": "online" if online else "offline"},
        )
        return await self.publish(
            channel="ws:presence",
            event="device_online" if online else "device_offline",
            data={
                "device_id": device_id,
                "user_id": user_id,
                "connected_at": connected_at,
            },
        )

    async def subscribe(
        self,
        channel: str,
        handler: Callable[[dict[str, Any]], Coroutine],
    ):
        """
        Subscribe to a channel with a handler function.

        Args:
            channel: The channel to subscribe to
            handler: Async function to call when a message is received
        """
        full_channel = self._get_channel_name(channel)

        async with self._lock:
            if full_channel not in self._handlers:
                # Subscribe to the channel in Redis
                if self._pubsub is None:
                    r = await self._get_redis()
                    self._pubsub = r.pubsub()

                await self._pubsub.subscribe(full_channel)
                self._handlers[full_channel] = []
                logger.debug("Subscribed to Redis channel: %s", full_channel)

            self._handlers[full_channel].append(handler)

        # Start the subscriber task if not running
        if not self._running:
            await self._start_subscriber()

    async def unsubscribe(
        self,
        channel: str,
        handler: Callable[[dict[str, Any]], Coroutine],
    ):
        """
        Unsubscribe a handler from a channel.

        Args:
            channel: The channel to unsubscribe from
            handler: The handler to remove
        """
        full_channel = self._get_channel_name(channel)

        async with self._lock:
            if full_channel in self._handlers:
                try:
                    self._handlers[full_channel].remove(handler)
                except ValueError:
                    logger.debug(
                        "Handler already removed from channel %s", full_channel
                    )

                # If no more handlers, unsubscribe from Redis
                if not self._handlers[full_channel]:
                    del self._handlers[full_channel]
                    if self._pubsub:
                        await self._pubsub.unsubscribe(full_channel)
                        logger.debug(
                            "Unsubscribed from Redis channel: %s", full_channel
                        )

    async def _start_subscriber(self):
        """Start the background task that listens for Redis messages."""
        if self._running:
            return

        self._running = True
        self._subscriber_task = asyncio.create_task(self._subscriber_loop())
        logger.info("Started Redis Pub/Sub subscriber loop")

    async def _subscriber_loop(self):
        """Background loop that receives messages from Redis and dispatches to handlers."""
        try:
            while self._running and self._pubsub:
                try:
                    message = await self._pubsub.get_message(
                        ignore_subscribe_messages=True,
                        timeout=1.0,
                    )

                    if message is None:
                        continue

                    if message["type"] != "message":
                        continue

                    channel = message["channel"]
                    try:
                        data = json.loads(message["data"])
                    except json.JSONDecodeError:
                        logger.warning("Invalid JSON in message on %s", channel)
                        continue

                    # Dispatch to handlers
                    async with self._lock:
                        handlers = list(self._handlers.get(channel, []))

                    # Run handlers concurrently and bound each one with a
                    # timeout so a single slow/stuck client (e.g. a WebSocket
                    # send that never drains) cannot head-of-line-block the
                    # dispatch for every other subscriber.
                    async def _dispatch(handler, data=data, channel=channel):
                        try:
                            await asyncio.wait_for(handler(data), timeout=5.0)
                        except TimeoutError:
                            logger.warning("Handler timed out on %s", channel)
                        except Exception as e:
                            logger.error("Handler error on %s: %s", channel, e)

                    if handlers:
                        await asyncio.gather(*(_dispatch(h) for h in handlers))

                except asyncio.CancelledError:
                    break
                except Exception as e:
                    logger.error("Error in subscriber loop: %s", e)
                    await asyncio.sleep(1)  # Backoff on error

        finally:
            self._running = False
            logger.info("Redis Pub/Sub subscriber loop stopped")

    async def stop(self):
        """Stop the subscriber and close connections."""
        self._running = False

        if self._subscriber_task:
            self._subscriber_task.cancel()
            try:
                await self._subscriber_task
            except asyncio.CancelledError:
                logger.debug("Redis subscriber task cancelled during shutdown")
            self._subscriber_task = None

        if self._pubsub:
            await self._pubsub.aclose()
            self._pubsub = None

        if self._redis:
            await self._redis.aclose()
            self._redis = None

        logger.info("Redis event service stopped")


# Global singleton instance
_redis_event_service: RedisEventService | None = None


def get_redis_event_service() -> RedisEventService:
    """Get the global Redis event service instance."""
    global _redis_event_service
    if _redis_event_service is None:
        _redis_event_service = RedisEventService()
    return _redis_event_service


async def notify_metadata_updated(
    item_guid: UUID, *, success: bool | None = None, translation_failed: bool = False
) -> None:
    """Signal a committed edit without exposing the text or artwork to subscribers."""
    try:
        payload = {} if success is None else {"success": success}
        if translation_failed:
            payload["translation_failed"] = True
        await get_redis_event_service().publish_media_item_updated(
            item_guid, "metadata_updated", payload
        )
    except Exception as exc:
        logger.warning(
            "Metadata notification for %s failed (%s)", item_guid, type(exc).__name__
        )


async def shutdown_redis_event_service():
    """Shutdown the global Redis event service."""
    global _redis_event_service
    if _redis_event_service is not None:
        await _redis_event_service.stop()
        _redis_event_service = None
