"""Administrator-managed API keys and self-service, account-scoped MCP keys."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from streamarr.api.dependencies import CurrentSuperuser, DatabaseSession
from streamarr.api.rate_limit import rate_limit
from streamarr.core.config import get_app_url
from streamarr.modules.admin.schemas.activity_log import ActivityLogCreate
from streamarr.modules.admin.services.activity_log import ActivityLogService
from streamarr.modules.auth.models.api_key import ApiKey
from streamarr.modules.auth.security.api_key_utils import (
    MCP_KEY_PREFIX,
    api_key_display_prefix,
    generate_api_key,
    hash_api_key,
)
from streamarr.modules.auth.security.dependencies import (
    get_interactive_session,
    require_mcp_access,
)
from streamarr.modules.auth.security.mcp_permissions import McpPermission
from streamarr.modules.users.models.user import User
from streamarr.modules.users.services.permission import PermissionService

router = APIRouter()


class McpKeyCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str = Field(..., min_length=1, max_length=100)
    mcp_permissions: list[McpPermission] = Field(
        default_factory=list, max_length=len(McpPermission)
    )


class ApiKeyCreate(McpKeyCreate):
    user_guid: uuid.UUID | None = None
    scope: Literal["api", "mcp"] = "api"


class ApiKeyRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    guid: uuid.UUID
    name: str
    key_prefix: str
    mcp_permissions: list[McpPermission]
    user_guid: uuid.UUID
    created_by_guid: uuid.UUID | None
    created_at: datetime
    last_used_at: datetime | None
    revoked_at: datetime | None


class ApiKeyCreateResponse(ApiKeyRead):
    key: str


@router.get("", response_model=list[ApiKeyRead])
async def list_api_keys(db: DatabaseSession, current_user: CurrentSuperuser):
    """List all API keys visible to administrators."""
    result = await db.execute(select(ApiKey).order_by(ApiKey.created_at.desc()))
    return result.scalars().all()


class MCPAccess(BaseModel):
    enabled: bool
    available_permissions: list[McpPermission]
    endpoint: str
    keys: list[ApiKeyRead]


def _mcp_keys(user_guid: uuid.UUID):
    return select(ApiKey).where(
        ApiKey.user_guid == user_guid,
        ApiKey.key_prefix.startswith(MCP_KEY_PREFIX, autoescape=True),
        ApiKey.revoked_at.is_(None),
    )


async def _access(
    db: DatabaseSession, user_guid: uuid.UUID, *, enabled: bool
) -> MCPAccess:
    result = await db.execute(_mcp_keys(user_guid).order_by(ApiKey.created_at.desc()))
    return MCPAccess(
        enabled=enabled,
        available_permissions=list(McpPermission) if enabled else [],
        endpoint=f"{get_app_url()}/api/mcp",
        keys=[ApiKeyRead.model_validate(row) for row in result.scalars()],
    )


@router.get("/mcp", response_model=MCPAccess)
async def mcp_access(
    user_guid: uuid.UUID, db: DatabaseSession, current_user: CurrentSuperuser
):
    """An admin can always inspect and revoke keys, even while access is blocked."""
    policy = await PermissionService(db).resolve_user_permissions(user_guid)
    return await _access(db, user_guid, enabled=policy.mcp_enabled)


async def _mcp_owner(
    db: DatabaseSession,
    signed_in: Annotated[tuple[User, int, dict], Depends(get_interactive_session)],
) -> User:
    user = signed_in[0]
    await require_mcp_access(db, user)
    return user


McpOwner = Annotated[User, Depends(_mcp_owner)]


@router.get("/mcp/me", response_model=MCPAccess)
async def my_mcp_access(db: DatabaseSession, owner: McpOwner):
    return await _access(db, owner.guid, enabled=True)


@router.post(
    "/mcp/me",
    response_model=ApiKeyCreateResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[
        Depends(rate_limit(scope="mcp-key", max_calls=10, window_seconds=60))
    ],
)
async def create_my_mcp_key(
    payload: McpKeyCreate, response: Response, db: DatabaseSession, owner: McpOwner
):
    """Only the signed-in account may be the owner. Never issue a general API key."""
    response.headers["Cache-Control"] = "no-store"
    return await _issue(db, owner, owner, payload, mcp=True)


@router.post("/mcp/me/{api_key_guid}/revoke", response_model=ApiKeyRead)
async def revoke_my_mcp_key(
    api_key_guid: uuid.UUID, db: DatabaseSession, owner: McpOwner
):
    key = await db.scalar(_mcp_keys(owner.guid).where(ApiKey.guid == api_key_guid))
    return await _revoke(db, owner, key)


@router.post(
    "", response_model=ApiKeyCreateResponse, status_code=status.HTTP_201_CREATED
)
async def create_api_key(
    payload: ApiKeyCreate,
    response: Response,
    db: DatabaseSession,
    current_user: CurrentSuperuser,
):
    """Create an API key. The raw key is returned only once."""
    user_guid = payload.user_guid or current_user.guid
    user = await db.get(User, user_guid)
    if not user or not user.is_active:
        raise HTTPException(status_code=404, detail="User not found")

    if payload.mcp_permissions and payload.scope != "mcp":
        raise HTTPException(
            status_code=422, detail="Only MCP keys have MCP permissions"
        )
    if payload.scope == "mcp":
        await require_mcp_access(db, user)
    response.headers["Cache-Control"] = "no-store"
    return await _issue(db, current_user, user, payload, mcp=payload.scope == "mcp")


async def _issue(
    db: DatabaseSession,
    current_user: User,
    user: User,
    payload: McpKeyCreate,
    *,
    mcp: bool,
) -> ApiKeyCreateResponse:
    raw_key = generate_api_key(mcp=mcp)
    api_key = ApiKey(
        guid=uuid.uuid4(),
        name=payload.name,
        key_prefix=api_key_display_prefix(raw_key),
        key_hash=hash_api_key(raw_key),
        mcp_permissions=sorted(set(payload.mcp_permissions)),
        user_guid=user.guid,
        created_by_guid=current_user.guid,
    )
    db.add(api_key)
    await db.commit()
    await db.refresh(api_key)
    await ActivityLogService(db).create(
        ActivityLogCreate(
            event_type="api_key.created",
            message=f"API key '{api_key.name}' was created",
            entity_type="api_key",
            entity_guid=api_key.guid,
        ),
        actor_guid=current_user.guid,
    )
    return ApiKeyCreateResponse(
        **ApiKeyRead.model_validate(api_key).model_dump(),
        key=raw_key,
    )


@router.post("/{api_key_guid}/revoke", response_model=ApiKeyRead)
async def revoke_api_key(
    api_key_guid: uuid.UUID,
    db: DatabaseSession,
    current_user: CurrentSuperuser,
):
    """Revoke an API key without deleting its audit metadata."""
    return await _revoke(db, current_user, await db.get(ApiKey, api_key_guid))


async def _revoke(
    db: DatabaseSession, current_user: User, api_key: ApiKey | None
) -> ApiKey:
    if not api_key:
        raise HTTPException(status_code=404, detail="API key not found")
    if api_key.revoked_at is None:
        api_key.revoked_at = datetime.now(UTC)
        await db.commit()
        await db.refresh(api_key)
        await ActivityLogService(db).create(
            ActivityLogCreate(
                event_type="api_key.revoked",
                message=f"API key '{api_key.name}' was revoked",
                entity_type="api_key",
                entity_guid=api_key.guid,
            ),
            actor_guid=current_user.guid,
        )
    return api_key


@router.delete("/{api_key_guid}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_api_key(
    api_key_guid: uuid.UUID,
    db: DatabaseSession,
    current_user: CurrentSuperuser,
):
    """Delete an API key record."""
    api_key = await db.get(ApiKey, api_key_guid)
    if not api_key:
        raise HTTPException(status_code=404, detail="API key not found")
    api_key_name = api_key.name
    await db.delete(api_key)
    await db.commit()
    await ActivityLogService(db).create(
        ActivityLogCreate(
            event_type="api_key.deleted",
            message=f"API key '{api_key_name}' was deleted",
            entity_type="api_key",
            entity_guid=api_key_guid,
        ),
        actor_guid=current_user.guid,
    )
