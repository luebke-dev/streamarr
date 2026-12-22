"""Shared validation and actions for media requests."""

from typing import Literal
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.acquisition import queries as queries
from streamarr.modules.acquisition.models.media_watch import MediaCase
from streamarr.modules.acquisition.services import acquisition as ac
from streamarr.modules.media.services.media_access import get_visible_media_item
from streamarr.modules.users.models.user import User
from streamarr.modules.users.schemas.group import EffectivePermissions


class Request(BaseModel):
    quality: Literal["auto", "hd", "4k"] = "auto"
    text: str = Field("", max_length=1500)


class Update(BaseModel):
    action: Literal["approve", "decline", "resolve", "comment", "cancel"]
    text: str = Field("", max_length=1500)


async def request(
    guid: UUID,
    body: Request,
    db: AsyncSession,
    user: User,
    permissions: EffectivePermissions,
):
    item = await get_visible_media_item(db, guid, user, permissions)
    return await ac.submit(db, user, item, "request", body.text, body.quality)


async def update_case(
    guid: UUID,
    body: Update,
    db: AsyncSession,
    user: User,
    permissions: EffectivePermissions,
    *,
    own_only: bool,
):
    case = await db.scalar(select(MediaCase).filter_by(guid=guid).with_for_update())
    if not case or (own_only and case.user_guid != user.guid):
        raise HTTPException(404)
    item = await get_visible_media_item(db, case.media_item_guid, user, permissions)
    action = body.action
    if action not in ("comment", "cancel") and own_only:
        raise HTTPException(403)
    await ac.transition(db, case, item, user.guid, action, body.text)
    return case
