"""Short-lived proof of server access before the first account exists."""

import hashlib
import secrets

from fastapi import HTTPException
from redis.exceptions import RedisError

from streamarr.infrastructure.cache.redis_client import get_redis

_KEY = "streamarr:install:setup-key"
TTL_SECONDS = 1800


def _digest(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


async def issue_setup_key() -> str:
    key = secrets.token_urlsafe(24)
    await (await get_redis()).set(_KEY, _digest(key), ex=TTL_SECONDS)
    return key


async def require_setup_key(key: str | None) -> None:
    try:
        expected = await (await get_redis()).get(_KEY) if key else None
    except RedisError as exc:
        raise HTTPException(503, "Setup verification unavailable") from exc
    if not expected or not key or not secrets.compare_digest(_digest(key), expected):
        raise HTTPException(403, "Invalid or expired setup key")


async def revoke_setup_key() -> None:
    await (await get_redis()).delete(_KEY)
