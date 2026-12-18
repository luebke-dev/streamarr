"""FastAPI dependencies for authentication."""

import hmac
import ipaddress
import logging
from datetime import UTC, datetime
from uuid import UUID

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import HTTPConnection

from ..config import settings
from ..database import get_db_session
from ..models.api_key import ApiKey
from ..models.user import User
from ..services.permission import PermissionService
from .api_key_utils import API_KEY_PREFIX, MCP_KEY_PREFIX, hash_api_key
from .cookies import REFRESH_COOKIE_NAME
from .jwt_handler import jwt_handler
from .oidc_client import oidc_client
from .token_revocation import assert_refresh_usable

logger = logging.getLogger(__name__)

# HTTP Bearer Token Schema
security = HTTPBearer(auto_error=False)


async def _resolve_user_from_token(
    token: str,
    expected_type: str,
    session: AsyncSession,
) -> tuple[User | None, dict | None]:
    """Verify a JWT token and load the associated user.

    Returns (user, payload) on success, (None, None) on failure.
    Raises HTTPException for specific error conditions.
    """
    payload = jwt_handler.verify_token(token)
    if not payload:
        return None, None

    if payload.get("type") != expected_type:
        return None, None

    user_id = payload.get("sub")
    if not user_id:
        return None, None

    try:
        guid = UUID(str(user_id))
    except ValueError:
        return None, None
    user = await session.get(User, guid)
    if not user or not user.is_active:
        return None, None

    # Instant revocation: reject tokens issued before a password-reset cutoff.
    if user.token_valid_after is not None:
        iat = payload.get("iat")
        if iat is None:
            return None, None
        iat_dt = datetime.fromtimestamp(iat, tz=UTC)
        cutoff = user.token_valid_after
        if cutoff.tzinfo is None:
            cutoff = cutoff.replace(tzinfo=UTC)
        if iat_dt < cutoff:
            return None, None

    if not await device_session_valid(session, guid, payload):
        return None, None
    return user, payload


async def device_session_valid(session: AsyncSession, user_id: UUID, claims: dict) -> bool:
    """Old device-bound tokens are valid only until the first revocation."""
    from ..models.device import Device

    device_id = claims.get("device_id")
    if not device_id:
        return "device_session" not in claims
    try:
        generation = UUID(str(claims["device_session"])) if "device_session" in claims else None
    except ValueError:
        return False
    result = await session.scalar(select(Device.guid).where(
        Device.user_id == user_id,
        Device.device_id == device_id,
        Device.is_active.is_(True),
        Device.session_id == generation,
    ))
    return result is not None


async def _resolve_user_from_api_key(
    raw_key: str,
    session: AsyncSession,
    *,
    mcp: bool = False,
) -> User | None:
    """Load the active user for an unrevoked API key."""
    if not raw_key.startswith(MCP_KEY_PREFIX if mcp else API_KEY_PREFIX):
        return None

    key_hash = hash_api_key(raw_key)
    result = await session.execute(
        select(ApiKey).where(ApiKey.key_hash == key_hash, ApiKey.revoked_at.is_(None))
    )
    api_key = result.scalars().first()
    if not api_key or not hmac.compare_digest(api_key.key_hash, key_hash):
        return None

    user = await session.get(User, api_key.user_guid)
    if not user or not user.is_active:
        return None

    api_key.last_used_at = datetime.now(UTC)
    await session.commit()
    return user


def _real_client_ip(request: HTTPConnection | None) -> str | None:
    """Resolve the true client IP, honouring the trusted reverse-proxy chain.

    Each trusted proxy *appends* its peer to X-Forwarded-For, so the client
    address the outermost trusted proxy observed sits ``trusted_proxy_count``
    entries from the right — a position a client cannot forge by prepending
    values. Falls back to the TCP peer when the header is absent or the proxy
    count doesn't line up. Mirrors ``api.rate_limit._default_key``.
    """
    if request is None:
        return None
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        parts = [p.strip() for p in forwarded.split(",") if p.strip()]
        idx = len(parts) - settings.trusted_proxy_count
        if 0 <= idx < len(parts):
            return parts[idx]
    if request.client and request.client.host:
        return request.client.host
    return None


def _is_remote_request(request: HTTPConnection | None) -> bool:
    """Best-effort remote/local classifier for user remote-access policy.

    Classifies the real client IP (behind the trusted proxy chain), not the
    proxy's own address — otherwise every request would look local and the
    per-user remote-access gate would never trigger.
    """
    if request and getattr(request, "headers", {}).get("x-streamarr-remote") == "1":
        return True
    host = _real_client_ip(request)
    if not host:
        return False
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return host not in {"localhost"}
    return not (address.is_loopback or address.is_private or address.is_link_local)


async def _enforce_user_policy(
    user: User,
    session: AsyncSession,
    request: HTTPConnection | None,
) -> None:
    """Enforce schedule and remote-access policy for authenticated users."""
    if user.is_superuser:
        return

    permissions = await PermissionService(session).resolve_user_permissions(user.guid)
    if not permissions.access_schedule_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access is not allowed at this time",
        )
    if _is_remote_request(request) and not permissions.remote_access_enabled:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Remote access is not allowed for this user",
        )


async def get_current_user_optional(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(security),
    session: AsyncSession = Depends(get_db_session),
) -> User | None:
    """Optional authentication — returns None if no valid token is present.

    DB or transport errors propagate so a backend outage surfaces as 5xx
    instead of silently downgrading the caller to "anonymous". Only token /
    payload problems (which ``_resolve_user_from_token`` already returns as
    ``None``) are treated as "no user".
    """
    if not credentials:
        return None

    try:
        user, _ = await _resolve_user_from_token(
            credentials.credentials, "access", session
        )
        if user:
            await _enforce_user_policy(user, session, request)
            return user
        user = await _resolve_user_from_api_key(credentials.credentials, session)
        if user:
            await _enforce_user_policy(user, session, request)
        return user
    except SQLAlchemyError:
        # DB outage — make it loud.
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database unavailable",
        )


async def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials = Depends(security),
    session: AsyncSession = Depends(get_db_session),
) -> User:
    """Required authentication — raises 401 if no valid token is present."""
    if not credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
            headers={"WWW-Authenticate": "Bearer"},
        )

    user, claims = await _resolve_user_from_token(credentials.credentials, "access", session)
    request.state.login_device = (claims or {}).get("device_id")
    if not user:
        user = await _resolve_user_from_api_key(credentials.credentials, session)

    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token",
            headers={"WWW-Authenticate": "Bearer"},
        )

    await _enforce_user_policy(user, session, request)
    return user


async def get_pairing_session(
    request: Request,
    credentials: HTTPAuthorizationCredentials = Depends(security),
    session: AsyncSession = Depends(get_db_session),
) -> tuple[User, int, dict]:
    """Only interactive access tokens may approve new sessions, never API keys."""
    if not credentials:
        raise HTTPException(401, "Sign in required")
    user, claims = await _resolve_user_from_token(credentials.credentials, "access", session)
    if not user or not claims or not isinstance(claims.get("iat"), int):
        raise HTTPException(401, "Interactive sign-in required")
    await _enforce_user_policy(user, session, request)
    return user, claims["iat"], device_claims(claims)


def device_claims(payload: dict) -> dict:
    return {k: payload[k] for k in ("device_id", "device_session") if k in payload}


async def get_mcp_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials = Depends(security),
    session: AsyncSession = Depends(get_db_session),
) -> User:
    """MCP credentials and general API credentials are mutually exclusive."""
    user = None
    if credentials:
        user = await _resolve_user_from_api_key(credentials.credentials, session, mcp=True)
    if not user:
        raise HTTPException(401, "MCP key required", headers={"WWW-Authenticate": "Bearer"})
    await _enforce_user_policy(user, session, request)
    return user


async def get_current_superuser(
    current_user: User = Depends(get_current_user), request: Request = None
) -> User:
    """Superuser authentication — only for administrators."""
    if request and request.headers.get("x-streamarr-remote") == "1":
        raise HTTPException(403, "Use your local server address for administration")
    if not current_user.is_superuser:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Not enough permissions"
        )

    return current_user


def require_oidc_enabled():
    """Dependency that checks if OIDC is enabled."""
    if not oidc_client.is_enabled():
        raise HTTPException(
            status_code=status.HTTP_501_NOT_IMPLEMENTED,
            detail="OIDC authentication is not configured",
        )


async def verify_refresh_token(
    request: Request,
    credentials: HTTPAuthorizationCredentials = Depends(security),
    session: AsyncSession = Depends(get_db_session),
) -> tuple[User, str]:
    """Verify a refresh token and return (User, JTI).

    The token comes from the httpOnly ``streamarr_refresh`` cookie (web clients)
    or the Authorization header (native clients / API scripts).
    """
    token = request.cookies.get(REFRESH_COOKIE_NAME) if request else None
    if not token and credentials:
        token = credentials.credentials
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
            headers={"WWW-Authenticate": "Bearer"},
        )

    user, payload = await _resolve_user_from_token(token, "refresh", session)

    if not user or not payload:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid refresh token",
            headers={"WWW-Authenticate": "Bearer"},
        )

    await _enforce_user_policy(user, session, request)

    jti = payload.get("jti")
    if not jti:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token payload",
            headers={"WWW-Authenticate": "Bearer"},
        )

    # Reject rotated (replayed) or bulk-revoked (logout / password reset)
    # refresh tokens.
    await assert_refresh_usable(user.guid, jti, payload.get("iat"))

    request.state.device_claims = device_claims(payload)
    return user, jti
