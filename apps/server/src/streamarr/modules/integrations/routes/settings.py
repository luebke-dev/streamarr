"""Only an interactive Streamarr user may approve, create or disconnect a grant."""

from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from sqlalchemy import update

from streamarr.api.dependencies import DatabaseSession
from streamarr.api.rate_limit import rate_limit
from streamarr.core.config import get_app_url
from streamarr.modules.auth.security.dependencies import get_interactive_session
from streamarr.modules.integrations.models.grant import IntegrationGrant
from streamarr.modules.integrations.services import flows, tokens
from streamarr.modules.integrations.services.scopes import (
    API_SCOPES,
    CATALOG,
    MCP,
    PERSONAL,
)
from streamarr.modules.users.models.user import User

router = APIRouter(prefix="/integrations", tags=["integrations"])
SignedIn = Annotated[tuple[User, int, dict], Depends(get_interactive_session)]
_limit = rate_limit(scope="integration-consent", max_calls=30, window_seconds=60)


class ConsentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request: str = Field(min_length=8, max_length=80)


class ConsentDecision(ConsentRequest):
    approve: StrictBool
    scopes: list[str] = Field(default_factory=list, max_length=24)


class PersonalKey(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=100)
    scopes: list[str] = Field(
        default_factory=lambda: [CATALOG], max_length=len(API_SCOPES)
    )


@router.post("/consent", dependencies=[Depends(_limit)])
async def consent(db: DatabaseSession, signed_in: SignedIn, data: ConsentRequest):
    pending = await flows.pending(db, signed_in[0], data.request)
    return {
        "name": pending.name,
        "kind": "mcp" if pending.target == MCP else "home_assistant",
        "scopes": pending.scopes,
        "required": pending.required,
        "redirect_uri": pending.redirect_uri,
        "user_code": pending.user_code,
        "server": pending.origin,
    }


@router.post("/decision", dependencies=[Depends(_limit)])
async def decide(db: DatabaseSession, signed_in: SignedIn, data: ConsentDecision):
    callback = await flows.decide(
        db, signed_in[0], data.request, data.scopes, data.approve
    )
    return JSONResponse(
        {"redirect_uri": callback}, headers={"Cache-Control": "no-store"}
    )


@router.get("/connections")
async def connections(db: DatabaseSession, signed_in: SignedIn):
    now = datetime.now(UTC)
    rows = await db.scalars(
        tokens.active_grants(signed_in[0], now).order_by(
            IntegrationGrant.created_at.desc()
        )
    )
    return {
        "available_scopes": API_SCOPES,
        "api_endpoint": get_app_url() + PERSONAL,
        "items": [
            {
                "guid": row.guid,
                "kind": "mcp"
                if row.resource.endswith(MCP)
                else "home_assistant"
                if row.client_id
                else "api",
                "name": row.name,
                "scopes": row.scopes,
                "created_at": row.created_at,
                "last_used_at": row.last_used_at,
                "expires_at": row.expires_at,
            }
            for row in rows
        ],
    }


@router.post("/keys", dependencies=[Depends(_limit)])
async def create_key(
    db: DatabaseSession, request: Request, signed_in: SignedIn, data: PersonalKey
):
    result = await tokens.issue(
        db,
        request,
        user_guid=signed_in[0].guid,
        approved_at=datetime.now(UTC),
        name=data.name,
        target=PERSONAL,
        client_id=None,
        scopes=data.scopes,
    )
    return JSONResponse(
        {"token": result["access_token"]},
        status_code=201,
        headers={"Cache-Control": "no-store"},
    )


@router.delete("/connections/{guid}", status_code=204)
async def disconnect(db: DatabaseSession, signed_in: SignedIn, guid: UUID):
    match = await db.scalar(
        update(IntegrationGrant)
        .where(
            IntegrationGrant.guid == guid,
            IntegrationGrant.user_guid == signed_in[0].guid,
            IntegrationGrant.revoked_at.is_(None),
        )
        .values(revoked_at=datetime.now(UTC))
        .returning(IntegrationGrant.guid)
    )
    if not match:
        raise HTTPException(404, "Connection not found")
    await db.commit()
    return Response(status_code=204)
