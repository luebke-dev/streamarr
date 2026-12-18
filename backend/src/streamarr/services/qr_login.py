"""One-time grants bound to the receiving client's S256 proof."""

import hashlib
import json
import secrets
from datetime import UTC
from uuid import UUID

from fastapi import HTTPException, Request
from redis.exceptions import RedisError
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth.dependencies import _enforce_user_policy, device_session_valid
from ..auth.token_revocation import assert_pairing_session_valid
from ..models.user import User
from .rate_limiter import get_redis

TTL = 120


def _key(grant: str, challenge: str) -> str:
    return "auth:qr:" + hashlib.sha256(f"{grant}:{challenge}".encode()).hexdigest()


async def approve(
    user: User, challenge: str, issued: int, claims: dict | None = None
) -> str:
    grant = secrets.token_urlsafe(32)
    try:
        store = await get_redis()
        await store.set(
            _key(grant, challenge),
            json.dumps([str(user.guid), issued, claims or {}]),
            ex=TTL,
        )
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
    except RedisError as exc:
        raise HTTPException(503, "Pairing unavailable") from exc
    denied = HTTPException(401, "Invalid or expired pairing")
    if not value:
        raise denied
    try:
        guid, issued, claims = json.loads(value)
    except ValueError as exc:
        raise denied from exc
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
    await assert_pairing_session_valid(user.guid, int(issued))
    await _enforce_user_policy(user, session, request)
    return user
