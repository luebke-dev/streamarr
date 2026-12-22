"""Fail-closed refresh rotation and account-wide revocation for password resets."""

import logging
import time

from fastapi import HTTPException, status
from redis.exceptions import RedisError

from streamarr.infrastructure.cache.redis_client import get_redis
from streamarr.modules.auth.security.jwt_handler import jwt_handler

logger = logging.getLogger(__name__)

_REFRESH_TTL_SECONDS = jwt_handler.refresh_token_expire_days * 86400
_ROTATED_PREFIX = "streamarr:auth:rt_rotated:"
_REVOKE_BEFORE_PREFIX = "streamarr:auth:revoke_before:"

# Validate the account cutoff and spend the JTI in one Redis operation.
_CONSUME = """
local cutoff = redis.call('GET', KEYS[1])
if cutoff and tonumber(ARGV[1]) < tonumber(cutoff) then return 0 end
if redis.call('SET', KEYS[2], '1', 'NX', 'EX', ARGV[2]) then return 1 end
return 0
"""


async def consume_refresh(user_guid, jti: str, iat: int | float | None) -> None:
    if not jti or type(iat) not in (int, float):
        raise HTTPException(401, "Invalid refresh token")
    try:
        redis = await get_redis()
        accepted = await redis.eval(
            _CONSUME, 2, _REVOKE_BEFORE_PREFIX + str(user_guid),
            _ROTATED_PREFIX + jti, iat, _REFRESH_TTL_SECONDS,
        )
    except RedisError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Authentication store unavailable") from exc
    if not accepted:
        raise HTTPException(401, "Refresh token has been revoked")


async def assert_not_revoked(user_guid, issued: int, *, inclusive: bool = False) -> None:
    """Check account-wide revocation for reusable push credentials and QR grants."""
    try:
        redis = await get_redis()
        cutoff = await redis.get(_REVOKE_BEFORE_PREFIX + str(user_guid))
        if cutoff is not None and (issued < float(cutoff) or (inclusive and issued == float(cutoff))):
            raise HTTPException(401, "Session revoked")
    except (RedisError, ValueError) as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Authentication store unavailable") from exc


async def revoke_user_refresh_tokens(user_guid) -> None:
    """Revoke every refresh token issued to a user up to now. Best-effort.

    Used by password reset and legacy unbound sign-ins. Tokens issued afterwards (e.g. the pair
    minted by a subsequent login) are unaffected.
    """
    try:
        redis = await get_redis()
        await redis.set(
            f"{_REVOKE_BEFORE_PREFIX}{user_guid}",
            str(int(time.time())),
            ex=_REFRESH_TTL_SECONDS,
        )
    except RedisError as e:
        logger.warning("Failed to revoke refresh tokens for user=%s: %s", user_guid, e)

    from streamarr.modules.gaming.services.game_push import revoke_owner

    try:
        await revoke_owner(str(user_guid))
    except RedisError:
        logger.warning("Failed to revoke Android subscriptions for user=%s", user_guid)
