"""One text Redis pool per event loop. Pub/sub and binary clients own their pools."""

import asyncio

import redis.asyncio as redis

from streamarr.core.config import settings

_clients: dict[asyncio.AbstractEventLoop, redis.Redis] = {}


async def get_redis() -> redis.Redis:
    """Borrow the current loop's client. Only the application closes the pool."""
    loop = asyncio.get_running_loop()
    if loop not in _clients:
        for previous in tuple(_clients):
            if previous.is_closed():
                _clients.pop(previous, None)
        _clients[loop] = redis.from_url(
            settings.redis_url, encoding="utf-8", decode_responses=True
        )
    return _clients[loop]


async def close_redis() -> None:
    client = _clients.pop(asyncio.get_running_loop(), None)
    if client is not None:
        await client.aclose()
