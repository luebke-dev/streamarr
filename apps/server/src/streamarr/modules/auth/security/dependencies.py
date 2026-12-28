"""FastAPI dependencies for authentication."""

import asyncio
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

from streamarr.core.database import get_db_session
from streamarr.infrastructure.http.client_ip import real_client_ip
from streamarr.modules.auth.models.api_key import ApiKey
from streamarr.modules.auth.security.api_key_utils import (
    API_KEY_PREFIX,
    MCP_KEY_PREFIX,
    hash_api_key,
)
from streamarr.modules.auth.security.cookies import REFRESH_COOKIE_NAME
from streamarr.modules.auth.security.jwt_handler import jwt_handler
from streamarr.modules.auth.security.oidc_client import oidc_client
from streamarr.modules.auth.security.token_revocation import consume_refresh
from streamarr.modules.link.services import link_remote
from streamarr.modules.users.models.user import User
from streamarr.modules.users.schemas.group import EffectivePermissions
from streamarr.modules.users.services.permission import PermissionService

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

    user = await resolve_verified_user(payload, session)
    return (user, payload) if user else (None, None)


async def resolve_verified_user(payload: dict, session: AsyncSession) -> User | None:
    """Load an active user after signature, expiry and token type verification."""
    user_id = payload.get("sub")
    if not user_id:
        return None

    try:
        guid = UUID(str(user_id))
    except ValueError:
        return None
    user = await session.get(User, guid)
    if not user or not user.is_active:
        return None

    # Instant revocation: reject tokens issued before a password-reset cutoff.
    if user.token_valid_after is not None:
        iat = payload.get("iat")
        if iat is None:
            return None
        iat_dt = datetime.fromtimestamp(iat, tz=UTC)
        cutoff = user.token_valid_after
        if cutoff.tzinfo is None:
            cutoff = cutoff.replace(tzinfo=UTC)
        if iat_dt < cutoff:
            return None

    if not await device_session_valid(session, guid, payload):
        return None
    return user


async def device_session_valid(
    session: AsyncSession, user_id: UUID, claims: dict
) -> bool:
    """Old device-bound tokens are valid only until the first revocation."""
    from streamarr.modules.devices.models.device import Device

    device_id = claims.get("device_id")
    if not device_id:
        return "device_session" not in claims
    try:
        generation = (
            UUID(str(claims["device_session"])) if "device_session" in claims else None
        )
    except ValueError:
        return False
    result = await session.scalar(
        select(Device.guid).where(
            Device.user_id == user_id,
            Device.device_id == device_id,
            Device.is_active.is_(True),
            Device.session_id == generation,
        )
    )
    return result is not None


async def require_mcp_access(session: AsyncSession, user: User) -> EffectivePermissions:
    permissions = await PermissionService(session).resolve_user_permissions(user.guid)
    if not permissions.mcp_enabled:
        raise HTTPException(403, "MCP is disabled for this account")
    return permissions


async def _resolve_user_from_api_key(
    raw_key: str,
    session: AsyncSession,
    *,
    mcp_request: Request | None = None,
) -> User | None:
    """Load the active user for an unrevoked API key."""
    if not raw_key.startswith(
        MCP_KEY_PREFIX if mcp_request is not None else API_KEY_PREFIX
    ):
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

    if mcp_request is not None:
        mcp_request.state.mcp_policy = await require_mcp_access(session, user)
        mcp_request.state.mcp_permissions = frozenset(api_key.mcp_permissions)
    api_key.last_used_at = datetime.now(UTC)
    await session.commit()
    return user


def via_link(request: HTTPConnection | None) -> bool:
    return (
        request is not None
        and getattr(request, "headers", {}).get("x-streamarr-remote") == "1"
    )


async def admin_access_allowed(request: HTTPConnection | None) -> bool:
    """Check the transport separately from the account's administrator role."""
    return not via_link(request) or await asyncio.to_thread(
        link_remote.administration_enabled
    )


def can_manage_link_administration(request: HTTPConnection | None) -> bool:
    """An authenticated administrator must also be on the local network."""
    return bool(real_client_ip(request)) and not _is_remote_request(request)


def _is_remote_request(request: HTTPConnection | None) -> bool:
    """Best-effort remote/local classifier for user remote-access policy.

    Classifies the real client IP (behind the trusted proxy chain), not the
    proxy's own address — otherwise every request would look local and the
    per-user remote-access gate would never trigger.
    """
    if (
        via_link(request)
        or getattr(request, "scope", {}).get("streamarr.unverified_forward") is True
    ):
        return True
    host = real_client_ip(request)
    if not host:
        return False
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return host not in {"localhost"}
    return not (address.is_loopback or address.is_private or address.is_link_local)


async def enforce_user_policy(
    user: User,
    session: AsyncSession,
    request: HTTPConnection | None,
    *,
    permissions: EffectivePermissions | None = None,
) -> None:
    """Enforce schedule and remote-access policy for authenticated users."""
    if user.is_superuser:
        return

    if permissions is None:
        permissions = await PermissionService(session).resolve_user_permissions(
            user.guid
        )
    # CurrentUser is bound to this request's SQLAlchemy session. Also provide
    # the effective policy to list services that receive only the viewer.
    user._request_permissions = permissions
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
            await enforce_user_policy(user, session, request)
            return user
        user = await _resolve_user_from_api_key(credentials.credentials, session)
        if user:
            await enforce_user_policy(user, session, request)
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

    user, claims = await _resolve_user_from_token(
        credentials.credentials, "access", session
    )
    if request is not None:
        request.state.login_device = (claims or {}).get("device_id")
    if not user:
        user = await _resolve_user_from_api_key(credentials.credentials, session)

    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token",
            headers={"WWW-Authenticate": "Bearer"},
        )

    await enforce_user_policy(user, session, request)
    return user


async def get_interactive_session(
    request: Request,
    credentials: HTTPAuthorizationCredentials = Depends(security),
    session: AsyncSession = Depends(get_db_session),
) -> tuple[User, int, dict]:
    """Require a signed-in client when delegating access to a device or an assistant."""
    if not credentials:
        raise HTTPException(401, "Sign in required")
    user, claims = await _resolve_user_from_token(
        credentials.credentials, "access", session
    )
    if not user or not claims or type(claims.get("iat")) not in (int, float):
        raise HTTPException(401, "Interactive sign-in required")
    await enforce_user_policy(user, session, request)
    return user, int(claims["iat"]), device_claims(claims)


def device_claims(payload: dict) -> dict:
    return {k: payload[k] for k in ("device_id", "device_session") if k in payload}


async def get_mcp_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials = Depends(security),
    session: AsyncSession = Depends(get_db_session),
) -> User:
    """Accept an MCP key or an OAuth access token bound to this MCP resource."""
    from streamarr.core.config import get_app_url
    from streamarr.modules.integrations.services.scopes import MCP
    from streamarr.modules.integrations.services.tokens import (
        ACCESS_PREFIX,
        authenticate,
    )

    raw = credentials.credentials if credentials else ""
    if raw.startswith(ACCESS_PREFIX):
        access = await authenticate(session, request, raw, MCP)
        if access:
            request.state.mcp_policy = access.permissions
            request.state.mcp_permissions = frozenset(access.grant.scopes)
            return access.user
    elif raw.startswith(MCP_KEY_PREFIX):
        user = await _resolve_user_from_api_key(raw, session, mcp_request=request)
        if user:
            await enforce_user_policy(
                user, session, request, permissions=request.state.mcp_policy
            )
            return user

    meta = get_app_url() + "/.well-known/oauth-protected-resource" + MCP
    raise HTTPException(
        401,
        "MCP key or access token required",
        headers={"WWW-Authenticate": f'Bearer resource_metadata="{meta}"'},
    )


async def get_current_superuser(
    current_user: User = Depends(get_current_user), request: Request = None
) -> User:
    """Superuser authentication — only for administrators."""
    if not current_user.is_superuser:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Not enough permissions"
        )
    if not await admin_access_allowed(request):
        raise HTTPException(403, "Use your local server address for administration")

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

    await enforce_user_policy(user, session, request)

    jti = payload.get("jti")
    if not jti:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token payload",
            headers={"WWW-Authenticate": "Bearer"},
        )

    # Reject rotated (replayed) or bulk-revoked (logout / password reset)
    # refresh tokens.
    await consume_refresh(user.guid, jti, payload.get("iat"))

    if request is not None:
        request.state.device_claims = device_claims(payload)
    return user, jti
