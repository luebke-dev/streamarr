"""Bind a one-time approval to one service-issued media or Coordinator session."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.acquisition.models.media_watch import StreamAccessRequest
from streamarr.modules.acquisition.services.stream_requests import eligible, state
from streamarr.modules.admin.services.admin_playbacks import playback_ref
from streamarr.modules.media.models.media import MediaItem, MediaType
from streamarr.modules.users.models.user import User
from streamarr.modules.users.schemas.group import EffectivePermissions


def media_ref(token: str) -> str:
    # Do not keep bearer tokens in the database, client URLs or notifications.
    return "media:" + playback_ref(token)


def game_ref(session_id: str) -> str:
    return "game:" + session_id


def exception(p: EffectivePermissions, item: UUID) -> EffectivePermissions:
    # Only the single playback operation sees this copy. Catalog, offline and
    # other permissions on the original request remain intact.
    return p.model_copy(update={"stream_exception": item})


async def approval(
    db: AsyncSession,
    user: User,
    p: EffectivePermissions,
    media_id: UUID,
    request_id: UUID,
    *,
    lock: bool = False,
    game: bool = False,
) -> StreamAccessRequest:
    row = await db.get(
        StreamAccessRequest, request_id, with_for_update=lock, populate_existing=True
    )
    if not row or row.media_item_guid != media_id or row.user_guid != user.guid:
        raise HTTPException(404, "Unknown access request")
    if state(row, datetime.now(UTC)) != "approved":
        raise HTTPException(409, "Access request unavailable or already used")
    item = await db.get(MediaItem, media_id)
    if (
        not item
        or (item.media_type == MediaType.GAMES) != game
        or not eligible(user, p, item)
    ):
        raise HTTPException(403, "Access request no longer allowed")
    return row


async def before_start(
    db: AsyncSession,
    user: User,
    permissions: EffectivePermissions,
    media_id: UUID,
    request_id: UUID | None,
    *,
    game: bool = False,
) -> EffectivePermissions:
    if request_id is None:
        return permissions
    await approval(db, user, permissions, media_id, request_id, game=game)
    return exception(permissions, media_id)


@dataclass
class Admission:
    permissions: EffectivePermissions
    request_id: UUID | None
    bound: bool = False

    async def bind(
        self,
        db: AsyncSession,
        reference: str,
        session_id: str | None,
        device_guid: UUID | None = None,
    ) -> None:
        if not self.request_id:
            return
        row = await db.get(
            StreamAccessRequest,
            self.request_id,
            with_for_update=True,
            populate_existing=True,
        )
        if not row or row.status != "starting":
            raise HTTPException(409, "Playback approval was withdrawn")
        now = datetime.now(UTC)
        if not row.started_at:
            row.started_at = now
            # Videos finish with the player. A lost client cannot keep an
            # abandoned bearer token alive indefinitely.
            row.expires_at = now + (
                timedelta(minutes=row.minutes) if row.minutes else timedelta(days=1)
            )
        row.status = "active"
        row.stream_ref = reference
        row.session_id = session_id
        row.device_guid = device_guid
        await db.commit()
        self.bound = True


@asynccontextmanager
async def admission(
    db: AsyncSession,
    user: User,
    permissions: EffectivePermissions,
    media_id: UUID,
    request_id: UUID | None,
    *,
    game: bool = False,
    old_session: str | None = None,
    device: UUID | None = None,
) -> AsyncIterator[Admission]:
    if not request_id:
        yield Admission(permissions, None)
        return
    if old_session:
        row = await db.get(
            StreamAccessRequest,
            request_id,
            with_for_update=True,
            populate_existing=True,
        )
        item = await db.get(MediaItem, media_id)
        if (
            not row
            or row.user_guid != user.guid
            or row.media_item_guid != media_id
            or row.session_id != old_session
            or row.device_guid != device
            or state(row, datetime.now(UTC)) != "active"
            or not eligible(user, permissions, item)
        ):
            raise HTTPException(403, "No matching stream to seek")
    else:
        row = await approval(
            db, user, permissions, media_id, request_id, lock=True, game=game
        )
    # The player may commit its own session before returning a token. Reserve
    # under a row lock first so simultaneous devices cannot start twice.
    previous = row.status
    row.status = "starting"
    await db.commit()
    ticket = Admission(exception(permissions, media_id), request_id)
    try:
        yield ticket
    finally:
        if not ticket.bound:
            # Fetching a missing release, preparing a runner or a failed launch
            # does not spend the approval.
            await db.rollback()
            current = await db.get(
                StreamAccessRequest,
                request_id,
                with_for_update=True,
                populate_existing=True,
            )
            if current and current.status == "starting":
                current.status = previous
                await db.commit()


async def for_stream(
    db: AsyncSession,
    user: User,
    p: EffectivePermissions,
    item: MediaItem,
    reference: str,
) -> EffectivePermissions:
    if not p.request_access:
        return p
    row = await db.scalar(
        select(StreamAccessRequest).where(
            StreamAccessRequest.stream_ref == reference,
            StreamAccessRequest.user_guid == user.guid,
            StreamAccessRequest.media_item_guid == item.guid,
        )
    )
    if not row:
        return p
    if state(row, datetime.now(UTC)) != "active" or not eligible(user, p, item):
        raise HTTPException(403, "Stream approval ended")
    return exception(p, item.guid)


async def finish_access(db: AsyncSession, user_id: UUID, request_id: UUID) -> None:
    row = await db.get(
        StreamAccessRequest, request_id, with_for_update=True, populate_existing=True
    )
    if not row or row.user_guid != user_id or row.library is not None:
        raise HTTPException(404, "Unknown access request")
    if row.status == "active":
        row.status = "finished"
        row.expires_at = datetime.now(UTC)
        await db.commit()


async def finish_reference(db: AsyncSession, user_id: UUID, reference: str) -> None:
    row = await db.scalar(
        select(StreamAccessRequest)
        .where(
            StreamAccessRequest.stream_ref == reference,
            StreamAccessRequest.user_guid == user_id,
            StreamAccessRequest.status == "active",
        )
        .with_for_update()
    )
    if row:
        row.status = "finished"
        row.expires_at = datetime.now(UTC)
        await db.commit()
