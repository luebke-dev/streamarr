"""Request a one-off stream. Never modify the underlying library policy."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.acquisition.models.media_watch import StreamAccessRequest
from streamarr.modules.acquisition.services.review_alerts import commit_updates
from streamarr.modules.acquisition.services.time_requests import (
    TimeReason,
    can_request_time,
    grant_time,
    prepare_time,
)
from streamarr.modules.media.models.media import MediaItem, MediaType
from streamarr.modules.media.services.media_access import (
    can_access_library,
    can_read_media,
    server_allows_exception,
    title_denial,
)
from streamarr.modules.users.models.user import User
from streamarr.modules.users.schemas.group import EffectivePermissions
from streamarr.modules.users.services.library_usage import as_utc
from streamarr.modules.users.services.permission import PermissionService

VIDEO = {MediaType.MOVIES, MediaType.EPISODES}
SUPPORTED = VIDEO | {
    MediaType.GAMES,
    MediaType.BOOKS,
    MediaType.AUDIOBOOK_CHAPTERS,
    MediaType.SONGS,
}
OPEN = ("pending", "approved", "starting", "active")
START_WINDOW = timedelta(minutes=30)
PAGE_SIZE = 30


class ReviewDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["approve", "decline", "revoke"]
    minutes: int | None = Field(default=None, ge=1, le=1440, strict=True)


class AccessRow(BaseModel):
    guid: UUID
    media_item_guid: UUID | None
    library: str | None
    status: str
    reason: str
    requested_at: datetime
    expires_at: datetime
    minutes: int | None
    title: str | None
    media_type: MediaType | None
    requested_by: str | None


def state(entry: StreamAccessRequest, now: datetime) -> str:
    if entry.status in OPEN and as_utc(entry.expires_at) <= now:
        return "expired"
    return entry.status


async def _platform_permits(
    db, p: EffectivePermissions, item: MediaItem | None
) -> bool:
    if item is None or item.media_type != MediaType.GAMES:
        return True
    from streamarr.modules.gaming.services.container_profiles import permitted_game

    return await permitted_game(db, item, p)


def eligible(user: User, p: EffectivePermissions, item: MediaItem | None) -> bool:
    return bool(
        user.is_active
        and not user.is_superuser
        and p.user_id == user.guid
        and p.request_access
        and p.access_schedule_active
        and item is not None
        and item.media_type in SUPPORTED
        and can_access_library(user, p, item.media_type)
        and (item.media_type != MediaType.GAMES or p.max_game_streams > 0)
        and server_allows_exception(p, item)
        and title_denial(user, p, item) != "blocked"
    )


def public_row(entry, item, *, admin_name=None, visible=False) -> AccessRow:
    return AccessRow(
        guid=entry.guid,
        media_item_guid=entry.media_item_guid,
        library=entry.library,
        status=state(entry, datetime.now(UTC)),
        reason=entry.reason,
        requested_at=as_utc(entry.created_at),
        expires_at=as_utc(entry.expires_at),
        minutes=entry.minutes,
        requested_by=admin_name,
        title=item.title if item and visible else None,
        media_type=item.media_type if item and visible else None,
    )


async def submit(
    db: AsyncSession, user: User, p: EffectivePermissions, guid: UUID
) -> AccessRow:
    if not p.request_access:
        raise HTTPException(403, "Stream requests are not enabled for this account")
    await db.scalar(select(User.guid).where(User.guid == user.guid).with_for_update())
    item = await db.get(MediaItem, guid)
    if (
        not item
        or not eligible(user, p, item)
        or not await _platform_permits(db, p, item)
    ):
        raise HTTPException(404, "Title unavailable")
    reason = title_denial(user, p, item)
    if not reason:
        raise HTTPException(409, "Access is already allowed")
    now = datetime.now(UTC)
    existing = await db.scalar(
        select(StreamAccessRequest).where(
            StreamAccessRequest.user_guid == user.guid,
            StreamAccessRequest.media_item_guid == guid,
            StreamAccessRequest.status.in_(OPEN),
            StreamAccessRequest.expires_at > now,
        )
    )
    if existing is None:
        existing = StreamAccessRequest(
            user_guid=user.guid,
            media_item_guid=guid,
            reason=reason,
            status="pending",
            expires_at=now + timedelta(days=1),
        )
        await _notify(db, user, existing, item.title)
    return public_row(existing, item, visible=can_read_media(user, p, item))


async def _notify(
    db: AsyncSession, user: User, entry: StreamAccessRequest, subject: str
) -> None:
    db.add(entry)
    await db.flush()
    label = user.preferred_username or user.first_name or "Streamarr"
    await commit_updates(
        db, [entry], f"{label} · {subject}", needs_review=True, notify_owners=False
    )


async def submit_time(
    db: AsyncSession,
    user: User,
    p: EffectivePermissions,
    library: str,
    reason: TimeReason,
) -> AccessRow:
    entry, new = await prepare_time(db, user, p, library, reason, datetime.now(UTC))
    if new:
        await _notify(db, user, entry, library)
    return public_row(entry, None)


async def pending(
    db: AsyncSession, user: User, p: EffectivePermissions, offset: int
) -> list[AccessRow]:
    admin = user.is_superuser
    if not admin and not (
        p.request_access or p.request_time or p.request_outside_hours
    ):
        return []
    query = (
        select(StreamAccessRequest, MediaItem, User)
        .outerjoin(MediaItem, MediaItem.guid == StreamAccessRequest.media_item_guid)
        .join(User, User.guid == StreamAccessRequest.user_guid)
        .where(
            StreamAccessRequest.status.in_(OPEN),
            StreamAccessRequest.expires_at > datetime.now(UTC),
        )
        .order_by(StreamAccessRequest.created_at.desc(), StreamAccessRequest.guid)
        .offset(offset)
        .limit(PAGE_SIZE)
    )
    if not admin:
        query = query.where(StreamAccessRequest.user_guid == user.guid)
    result = []
    for entry, item, owner in await db.execute(query):
        if not admin:
            if entry.library:
                if not can_request_time(p, entry.library, entry.reason):
                    continue
            elif not eligible(user, p, item):
                continue
        result.append(
            public_row(
                entry,
                item,
                admin_name=(owner.preferred_username or owner.first_name or owner.email)
                if admin
                else None,
                visible=admin
                or entry.status in {"approved", "active"}
                or bool(item and can_read_media(user, p, item)),
            )
        )
    return result


async def decide(
    db: AsyncSession, admin: User, guid: UUID, decision: ReviewDecision
) -> AccessRow:
    entry = await db.get(
        StreamAccessRequest, guid, with_for_update=True, populate_existing=True
    )
    if not entry:
        raise HTTPException(404, "Unknown access request")
    now = datetime.now(UTC)
    allowed = ("approved", "active") if decision.action == "revoke" else ("pending",)
    if state(entry, now) not in allowed:
        raise HTTPException(409, "This request has already changed or expired")
    owner = await db.get(User, entry.user_guid)
    item = (
        await db.get(MediaItem, entry.media_item_guid)
        if entry.media_item_guid
        else None
    )
    if not owner or (not item and not entry.library):
        raise HTTPException(404, "Unknown access request")
    if decision.action == "approve":
        p = await PermissionService(db).resolve_user_permissions(owner.guid)
        if not owner.is_active or owner.is_superuser:
            raise HTTPException(409, "The account can no longer use this exception")
        if entry.library:
            await grant_time(db, p, entry, decision.minutes, now)
        elif item:
            if not eligible(owner, p, item) or not await _platform_permits(db, p, item):
                raise HTTPException(409, "The account can no longer use this exception")
            if (item.media_type in VIDEO) != (decision.minutes is None):
                raise HTTPException(422, "Set a duration only for open-ended streams")
            entry.status = "approved"
            entry.minutes = decision.minutes
            entry.expires_at = now + START_WINDOW
    else:
        entry.status = "declined" if decision.action == "decline" else "revoked"
        entry.expires_at = now
    entry.decided_by = admin.guid
    # Declined titles can still be hidden from the requester.
    await commit_updates(db, [entry], "Streamarr", event=entry.status)
    return public_row(entry, item, visible=True)


async def play_state(
    db: AsyncSession,
    user: User,
    p: EffectivePermissions,
    item: MediaItem,
) -> dict | None:
    """One action for the existing Play button, for the actual playable leaf."""
    from streamarr.modules.media.services.media_access import (
        library_for_media_type,
        time_denial,
    )

    if not await _platform_permits(db, p, item):
        return {"reason": "platform", "state": "locked"}
    library = library_for_media_type(item.media_type)
    denial = title_denial(user, p, item)
    approval = None
    if denial:
        if not eligible(user, p, item):
            return {"reason": denial, "state": "locked"}
        approval = await db.scalar(
            select(StreamAccessRequest).where(
                StreamAccessRequest.user_guid == user.guid,
                StreamAccessRequest.media_item_guid == item.guid,
                StreamAccessRequest.status.in_(OPEN),
                StreamAccessRequest.expires_at > datetime.now(UTC),
            )
        )
        if not approval:
            return {"reason": denial, "state": "request"}
        if approval.status != "approved":
            return {"reason": denial, "state": approval.status}
    if library and (clock := time_denial(p, item.media_type)):
        allowed = can_request_time(p, library, clock)
        pending = clock in p.library_time[library].pending
        status = ("pending" if pending else "request") if allowed else "locked"
        return {"reason": clock, "state": status, "library": library}
    if approval:
        return {
            "reason": denial,
            "state": "approved",
            "request_guid": str(approval.guid),
        }
    return None
