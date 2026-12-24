"""Shared validation and actions for media requests."""

from typing import Literal
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.acquisition.models.media_watch import (
    IssueReason,
    MediaIssue,
    MediaRequest,
)
from streamarr.modules.acquisition.services import acquisition as ac
from streamarr.modules.media.services.media_access import get_visible_media_item
from streamarr.modules.users.models.user import User
from streamarr.modules.users.schemas.group import EffectivePermissions


class Request(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field("", max_length=1500)


class Issue(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: IssueReason
    details: str | None = Field(default=None, max_length=1500)


class RequestUpdate(Request):
    action: Literal["approve", "decline", "comment", "cancel"]


class IssueUpdate(Request):
    action: Literal["resolve", "comment", "cancel"]


async def request(
    guid: UUID,
    body: Request,
    db: AsyncSession,
    user: User,
    permissions: EffectivePermissions,
):
    item = await get_visible_media_item(db, guid, user, permissions)
    return await ac.submit_request(db, user, item, body.text)


async def update_thread(
    guid: UUID,
    body: RequestUpdate | IssueUpdate,
    db: AsyncSession,
    user: User,
    permissions: EffectivePermissions,
    *,
    own_only: bool,
):
    model = MediaRequest if isinstance(body, RequestUpdate) else MediaIssue
    case = await db.scalar(select(model).filter_by(guid=guid).with_for_update())
    if not case or (own_only and case.user_guid != user.guid):
        raise HTTPException(404)
    item = await get_visible_media_item(db, case.media_item_guid, user, permissions)
    action = body.action
    if action not in ("comment", "cancel") and own_only:
        raise HTTPException(403)
    await ac.transition(db, case, item, user.guid, action, body.text)
    return case
