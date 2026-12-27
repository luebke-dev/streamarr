"""Grant-bound opaque access tokens and replay-detecting refresh rotation."""

import hmac
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from jose import JWTError, jwt
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import HTTPConnection

from streamarr.modules.auth.security.api_key_utils import hash_api_key
from streamarr.modules.auth.security.dependencies import (
    enforce_user_policy,
    require_mcp_access,
    resolve_verified_user,
)
from streamarr.modules.auth.security.jwt_handler import jwt_handler
from streamarr.modules.integrations.models.grant import IntegrationGrant
from streamarr.modules.integrations.services.scopes import (
    MCP,
    OAuthError,
    issuer,
    validate_scopes,
)
from streamarr.modules.users.models.user import User
from streamarr.modules.users.schemas.group import EffectivePermissions
from streamarr.modules.users.services.permission import PermissionService

ACCESS_PREFIX = "sai_"
ACCESS_SECONDS = 900
REFRESH_LIFETIME = timedelta(days=90)
MAX_GRANTS = 32


@dataclass(frozen=True)
class Credentials:
    user: User
    permissions: EffectivePermissions
    grant: IntegrationGrant


def _utc(stamp: datetime) -> datetime:
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=UTC)


async def _policy(
    db: AsyncSession, request: HTTPConnection, user: User, target: str
) -> EffectivePermissions:
    permissions = (
        await require_mcp_access(db, user)
        if target == MCP
        else await PermissionService(db).resolve_user_permissions(user.guid)
    )
    await enforce_user_policy(user, db, request, permissions=permissions)
    return permissions


async def _owner(
    db: AsyncSession,
    request: HTTPConnection,
    user_guid: UUID,
    approved_at: datetime,
    target: str,
) -> tuple[User, EffectivePermissions] | None:
    user = await resolve_verified_user(
        {"sub": str(user_guid), "iat": _utc(approved_at).timestamp()}, db
    )
    if not user:
        return None
    return user, await _policy(db, request, user, target)


async def authenticate(
    db: AsyncSession,
    request: HTTPConnection,
    token: str,
    target: str,
    *,
    touch: bool = True,
) -> Credentials | None:
    if not token.startswith(ACCESS_PREFIX) or len(token) > 128:
        return None
    now = datetime.now(UTC)
    grant = await db.scalar(
        select(IntegrationGrant).where(
            IntegrationGrant.access_hash == hash_api_key(token),
            IntegrationGrant.revoked_at.is_(None),
            IntegrationGrant.resource == issuer() + target,
        )
    )
    if not grant or (grant.expires_at and _utc(grant.expires_at) <= now):
        return None
    if grant.client_id and (
        not grant.access_expires_at or _utc(grant.access_expires_at) <= now
    ):
        return None
    if not validate_scopes(target, set(grant.scopes)):
        return None
    owner = await _owner(db, request, grant.user_guid, grant.created_at, target)
    if owner is None:
        return None
    if touch and (
        not grant.last_used_at or now - _utc(grant.last_used_at) >= timedelta(minutes=1)
    ):
        grant.last_used_at = now
        await db.commit()
    return Credentials(*owner, grant)


def _new_tokens(grant: IntegrationGrant) -> dict:
    token = ACCESS_PREFIX + secrets.token_urlsafe(32)
    grant.access_hash = hash_api_key(token)
    response = {
        "access_token": token,
        "token_type": "Bearer",
        "scope": " ".join(grant.scopes),
    }
    if grant.client_id:
        now = datetime.now(UTC)
        grant.access_expires_at = now + timedelta(seconds=ACCESS_SECONDS)
        grant.expires_at = now + REFRESH_LIFETIME
        refresh = jwt.encode(
            {
                "iss": issuer(),
                "aud": issuer() + "/api/oauth/token",
                "sub": str(grant.guid),
                "type": "integration_refresh",
                "client_id": grant.client_id,
                "jti": uuid4().hex,
                "exp": grant.expires_at,
            },
            jwt_handler.secret_key,
            algorithm=jwt_handler.algorithm,
        )
        grant.refresh_hash = hash_api_key(refresh)
        return {**response, "expires_in": ACCESS_SECONDS, "refresh_token": refresh}
    return response


def active_grants(user: User, now: datetime):
    """Use the same cutoff for display, issuance limits and token verification."""
    query = select(IntegrationGrant).where(
        IntegrationGrant.user_guid == user.guid,
        IntegrationGrant.revoked_at.is_(None),
        IntegrationGrant.expires_at.is_(None) | (IntegrationGrant.expires_at > now),
    )
    if user.token_valid_after is not None:
        query = query.where(IntegrationGrant.created_at >= user.token_valid_after)
    return query


async def issue(
    db: AsyncSession,
    request: HTTPConnection,
    *,
    user_guid: UUID,
    approved_at: datetime,
    name: str,
    target: str,
    scopes: list[str],
    client_id: str | None,
) -> dict:
    if not validate_scopes(target, set(scopes)):
        raise OAuthError("invalid_scope")
    if target == MCP and client_id is None:
        raise OAuthError("unauthorized_client")
    # Serialize creation for this owner, also when several consent tabs are open.
    await db.scalar(select(User.guid).where(User.guid == user_guid).with_for_update())
    owner = await _owner(db, request, user_guid, approved_at, target)
    if not owner:
        raise OAuthError("invalid_grant")
    now = datetime.now(UTC)
    active = await db.scalar(
        active_grants(owner[0], now)
        .with_only_columns(IntegrationGrant.guid)
        .offset(MAX_GRANTS - 1)
        .limit(1)
    )
    if active:
        raise OAuthError("access_denied")
    grant = IntegrationGrant(
        guid=uuid4(),
        user_guid=user_guid,
        name=name,
        client_id=client_id,
        resource=issuer() + target,
        scopes=sorted(set(scopes)),
        created_at=approved_at,
    )
    response = _new_tokens(grant)
    db.add(grant)
    await db.commit()
    return response


def _refresh_id(token: str, client_id: str) -> UUID:
    try:
        claims = jwt.decode(
            token,
            jwt_handler.secret_key,
            algorithms=[jwt_handler.algorithm],
            issuer=issuer(),
            audience=issuer() + "/api/oauth/token",
            options={"require_exp": True, "require_aud": True, "require_iss": True},
        )
        if (
            claims.get("type") == "integration_refresh"
            and claims.get("client_id") == client_id
        ):
            return UUID(claims["sub"])
    except (JWTError, ValueError, KeyError, TypeError):
        pass
    raise OAuthError("invalid_grant")


async def rotate(
    db: AsyncSession,
    request: HTTPConnection,
    token: str,
    client_id: str,
    resource: str | None,
    scope: str | None,
) -> dict:
    grant = await db.scalar(
        select(IntegrationGrant)
        .where(
            IntegrationGrant.guid == _refresh_id(token, client_id),
            IntegrationGrant.client_id == client_id,
            IntegrationGrant.revoked_at.is_(None),
        )
        .with_for_update()
    )
    now = datetime.now(UTC)
    if not grant or not grant.expires_at or _utc(grant.expires_at) <= now:
        raise OAuthError("invalid_grant")
    if resource is not None and resource != grant.resource:
        raise OAuthError("invalid_target")
    if scope and set(scope.split()) != set(grant.scopes):
        raise OAuthError("invalid_scope")
    if not hmac.compare_digest(grant.refresh_hash or "", hash_api_key(token)):
        # Only a valid, signed, previously issued token for this exact client
        # can revoke the family. An arbitrary token cannot lock an owner out.
        grant.revoked_at = now
        await db.commit()
        raise OAuthError("invalid_grant")
    target = grant.resource.removeprefix(issuer())
    if not validate_scopes(target, set(grant.scopes)):
        raise OAuthError("invalid_grant")
    if not await _owner(db, request, grant.user_guid, grant.created_at, target):
        raise OAuthError("invalid_grant")
    result = _new_tokens(grant)
    await db.commit()
    return result


async def revoke_token(db: AsyncSession, token: str, client_id: str) -> None:
    """RFC 7009. Revoking either token disconnects just its own grant."""
    if token.startswith(ACCESS_PREFIX):
        match = IntegrationGrant.access_hash == hash_api_key(token)
    else:
        try:
            match = IntegrationGrant.guid == _refresh_id(token, client_id)
        except OAuthError:
            return
    await db.execute(
        update(IntegrationGrant)
        .where(
            match,
            IntegrationGrant.client_id == client_id,
            IntegrationGrant.revoked_at.is_(None),
        )
        .values(revoked_at=datetime.now(UTC))
    )
    await db.commit()
