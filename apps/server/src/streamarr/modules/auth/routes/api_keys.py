"""Admin API key management."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from streamarr.api.dependencies import CurrentSuperuser, DatabaseSession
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
from streamarr.modules.auth.security.mcp_permissions import McpPermission
from streamarr.modules.users.models.user import User

router = APIRouter()


class ApiKeyCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    user_guid: uuid.UUID | None = None
    scope: Literal["api", "mcp"] = "api"
    mcp_permissions: list[McpPermission] = Field(
        default_factory=list, max_length=len(McpPermission)
    )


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
    available_permissions: list[McpPermission]
    endpoint: str
    keys: list[ApiKeyRead]


@router.get("/mcp", response_model=MCPAccess)
async def mcp_access(
    user_guid: uuid.UUID, db: DatabaseSession, current_user: CurrentSuperuser
):
    """Show only active MCP credentials for the selected account, never raw secrets."""
    result = await db.execute(
        select(ApiKey)
        .where(
            ApiKey.user_guid == user_guid,
            ApiKey.key_prefix.startswith(MCP_KEY_PREFIX, autoescape=True),
            ApiKey.revoked_at.is_(None),
        )
        .order_by(ApiKey.created_at.desc())
    )
    return MCPAccess(
        available_permissions=list(McpPermission),
        endpoint=f"{get_app_url()}/api/mcp",
        keys=[ApiKeyRead.model_validate(row) for row in result.scalars()],
    )


@router.post(
    "", response_model=ApiKeyCreateResponse, status_code=status.HTTP_201_CREATED
)
async def create_api_key(
    payload: ApiKeyCreate,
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
    raw_key = generate_api_key(mcp=payload.scope == "mcp")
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
    api_key = await db.get(ApiKey, api_key_guid)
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
