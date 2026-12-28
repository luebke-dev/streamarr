"""Only an administrator can give an account extra library time.

Extra active minutes and an exception to opening hours have independent
permissions, clocks and requests. Neither overrides title eligibility.
"""

from datetime import datetime, timedelta
from typing import Literal

from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.acquisition.models.media_watch import StreamAccessRequest
from streamarr.modules.users.models.user import User
from streamarr.modules.users.schemas.group import EffectivePermissions
from streamarr.modules.users.schemas.library_rules import TimeStatus

TimeReason = Literal["outside_hours", "budget_exhausted"]
WARNING_SECONDS = 300


def can_request_time(p: EffectivePermissions, library: str, reason: str) -> bool:
    if library not in p.allowed_libraries or not p.access_schedule_active:
        return False
    if library == "games" and not p.max_game_streams:
        return False
    clock = p.library_time.get(library)
    if clock and reason in clock.server_limits:
        return False
    if reason == "outside_hours":
        return p.request_outside_hours
    return reason == "budget_exhausted" and p.request_time


def requestable(p: EffectivePermissions, library: str, reason: str) -> TimeStatus:
    if not can_request_time(p, library, reason):
        raise HTTPException(403, "Request permission required")
    state = p.library_time.get(library)
    if state:
        left = (
            state.window_remaining_seconds
            if reason == "outside_hours"
            else state.budget_remaining_seconds
        )
        if left is not None and left <= WARNING_SECONDS:
            return state
    raise HTTPException(409, "The limit is not approaching")


def _until_reset(state: TimeStatus, now: datetime) -> datetime:
    # Only the limiting period matters. A weekly allowance must not be reset
    # at midnight just because an unrelated daily limit also exists.
    left = min(b.remaining_seconds for b in state.budgets)
    return min(
        datetime.fromisoformat(b.resets_at)
        if b.resets_at
        else now + timedelta(minutes=b.period_minutes or 1)
        for b in state.budgets
        if b.remaining_seconds == left
    )


async def prepare_time(
    db: AsyncSession,
    user: User,
    p: EffectivePermissions,
    library: str,
    reason: TimeReason,
    now: datetime,
) -> tuple[StreamAccessRequest, bool]:
    if user.is_superuser or not user.is_active or user.guid != p.user_id:
        raise HTTPException(403, "Account unavailable")
    requestable(p, library, reason)
    await db.scalar(select(User.guid).where(User.guid == user.guid).with_for_update())
    pending = await db.scalar(
        select(StreamAccessRequest).where(
            StreamAccessRequest.user_guid == user.guid,
            StreamAccessRequest.library == library,
            StreamAccessRequest.reason == reason,
            StreamAccessRequest.status == "pending",
            StreamAccessRequest.expires_at > now,
        )
    )
    if pending:
        return pending, False
    return StreamAccessRequest(
        user_guid=user.guid,
        library=library,
        reason=reason,
        status="pending",
        expires_at=now + timedelta(days=1),
    ), True


async def grant_time(
    db: AsyncSession,
    p: EffectivePermissions,
    entry: StreamAccessRequest,
    minutes: int | None,
    now: datetime,
) -> None:
    if not minutes or not entry.library:
        raise HTTPException(422, "Choose a duration in minutes")
    state = requestable(p, entry.library, entry.reason)
    previous = update(StreamAccessRequest).where(
        StreamAccessRequest.user_guid == entry.user_guid,
        StreamAccessRequest.library == entry.library,
        StreamAccessRequest.reason == entry.reason,
        StreamAccessRequest.status == "active",
        StreamAccessRequest.expires_at > now,
    )
    # Carry over what is still available, never the full earlier grant.
    await db.execute(
        previous.values(status="finished", expires_at=now).execution_options(
            synchronize_session=False
        )
    )
    entry.status = "active"
    entry.started_at = now
    entry.minutes = minutes
    if entry.reason == "outside_hours":
        entry.expires_at = now + timedelta(
            seconds=state.window_remaining_seconds or 0, minutes=minutes
        )
    else:
        entry.initial_seconds = state.budget_remaining_seconds or 0
        entry.expires_at = _until_reset(state, now)
