"""One-time grants bound to the receiving client's S256 proof."""

import asyncio
import hashlib
import json
import secrets
from datetime import UTC
from uuid import UUID

from fastapi import HTTPException, Request
from redis.exceptions import RedisError
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.infrastructure.cache.redis_client import get_redis
from streamarr.modules.auth.security.dependencies import (
    device_session_valid,
    enforce_user_policy,
)
from streamarr.modules.auth.security.token_revocation import assert_not_revoked
from streamarr.modules.link.services import cloud
from streamarr.modules.users.models.user import User

TTL = 120


async def available() -> bool:
    """Cache only the display hint. Neither approval nor redemption trusts it."""
    try:
        async with asyncio.timeout(1):
            private = cloud.key()
            if private is None:
                return False
            key = f"auth:qr:enabled:{cloud.origin()}:{cloud.public(private)}"
            store = await get_redis()
            cached = await store.get(key)
            if cached is not None:
                return cached == "1"
            try:
                await cloud.require_registration()
            except HTTPException:
                await store.set(key, "0", ex=10)
                return False
            await store.set(key, "1", ex=30)
            return True
    except (HTTPException, OSError, ValueError, RedisError):
        return False


def _key(grant: str, challenge: str) -> str:
    return "auth:qr:" + hashlib.sha256(f"{grant}:{challenge}".encode()).hexdigest()


def _pending_key(challenge: str) -> str:
    return "auth:qr:pending:" + challenge


async def pending(verifier: str) -> str | None:
    """Only the browser holding the original verifier can retrieve a local grant."""
    challenge = hashlib.sha256(verifier.encode()).hexdigest()
    try:
        store = await get_redis()
        grant = await store.get(_pending_key(challenge))
        if grant:
            await cloud.require_registration()
        return grant
    except RedisError as exc:
        raise HTTPException(503, "Pairing unavailable") from exc


async def approve(
    user: User, challenge: str, slot: str, issued: int, claims: dict | None = None
) -> str:
    installation = await cloud.require_registration(qr_slot=slot)
    grant = secrets.token_urlsafe(32)
    try:
        store = await get_redis()
        pipe = store.pipeline()
        pipe.set(
            _key(grant, challenge),
            json.dumps([str(user.guid), issued, claims or {}, installation]),
            ex=TTL,
        )
        pipe.set(_pending_key(challenge), grant, ex=TTL, nx=True)
        await pipe.execute()
    except RedisError as exc:
        raise HTTPException(503, "Pairing unavailable") from exc
    return grant


async def redeem(
    session: AsyncSession, request: Request, grant: str, verifier: str
) -> User:
    challenge = hashlib.sha256(verifier.encode()).hexdigest()
    key = _key(grant, challenge)
    try:
        store = await get_redis()
        value = await store.getdel(key)
        if value:
            await store.delete(_pending_key(challenge))
    except RedisError as exc:
        raise HTTPException(503, "Pairing unavailable") from exc
    denied = HTTPException(401, "Invalid or expired pairing")
    if not value:
        raise denied
    try:
        guid, issued, claims, installation = json.loads(value)
    except ValueError as exc:
        raise denied from exc
    if installation != await cloud.require_registration():
        raise denied
    if not await device_session_valid(session, UUID(guid), claims):
        raise denied
    user = await session.get(User, UUID(guid))
    if not user or not user.is_active:
        raise denied
    cutoff = user.token_valid_after
    if (
        cutoff
        and int(issued)
        < (cutoff if cutoff.tzinfo else cutoff.replace(tzinfo=UTC)).timestamp()
    ):
        raise denied
    await assert_not_revoked(user.guid, int(issued), inclusive=True)
    await enforce_user_policy(user, session, request)
    return user
