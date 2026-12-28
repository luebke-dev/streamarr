"""Accumulate active library intervals without retaining titles or positions."""

from collections import defaultdict
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.acquisition.models.media_watch import StreamAccessRequest
from streamarr.modules.users.models.usage import LibraryUsage
from streamarr.modules.users.models.user import User
from streamarr.modules.users.schemas.library_rules import LibraryTime, TimeStatus
from streamarr.modules.users.services.library_time import Interval, time_status

# Longest period is a local calendar month or 31 rolling days. Allow for DST.
RETENTION = timedelta(days=32)


def as_utc(value: datetime) -> datetime:
    return value.astimezone(UTC) if value.tzinfo else value.replace(tzinfo=UTC)


async def read_times(
    db: AsyncSession, user_id: UUID, clocks: dict[str, list[LibraryTime]], now: datetime
) -> dict[str, TimeStatus]:
    intervals: dict[str, list[Interval]] = defaultdict(list)
    timed = [key for key, rules in clocks.items() if any(r.budgets for r in rules)]
    if timed:
        rows = await db.execute(
            select(LibraryUsage.library, LibraryUsage.started_at, LibraryUsage.ended_at)
            .where(
                LibraryUsage.user_id == user_id,
                LibraryUsage.library.in_(timed),
                LibraryUsage.ended_at > now - RETENTION,
            )
            .order_by(LibraryUsage.started_at)
        )
        for name, start, end in rows:
            intervals[name].append((as_utc(start), as_utc(end)))
    if not clocks:
        return {}
    grants = await db.scalars(
        select(StreamAccessRequest)
        .where(
            StreamAccessRequest.user_guid == user_id,
            StreamAccessRequest.media_item_guid.is_(None),
            StreamAccessRequest.library.in_(clocks.keys()),
            StreamAccessRequest.status.in_(("pending", "active")),
            StreamAccessRequest.expires_at > now,
        )
        .order_by(StreamAccessRequest.created_at)
    )
    pending: dict[str, list[str]] = defaultdict(list)
    credit: dict[str, tuple[datetime, datetime, int, int]] = {}
    extensions: dict[str, datetime] = {}
    for entry in grants:
        key = entry.library
        if not key:
            continue
        if entry.status == "pending":
            pending[key].append(entry.reason)
        elif entry.reason == "outside_hours":
            extensions[key] = as_utc(entry.expires_at)
        elif entry.started_at and entry.minutes:
            credit[key] = (
                as_utc(entry.started_at),
                as_utc(entry.expires_at),
                entry.initial_seconds or 0,
                entry.minutes * 60,
            )
    result = {}
    for name, rules in clocks.items():
        state = time_status(
            rules,
            now,
            intervals[name],
            extra=credit.get(name),
            outside_until=extensions.get(name),
        )
        state.pending = pending[name]
        result[name] = state
    return result


async def record_usage(
    db: AsyncSession, user_id: UUID, intervals: dict[str, Interval]
) -> None:
    """Merge a trusted batch of observations while holding the account lock.

    No device or title IDs are stored. Duplicate updates from another API
    replica, a second device or a handoff cannot spend the same second twice.
    """
    if not intervals:
        return
    if not await db.scalar(
        select(User.guid).where(User.guid == user_id).with_for_update()
    ):
        return
    for name, (start, end) in intervals.items():
        if end <= start:
            continue
        overlap = list(
            await db.scalars(
                select(LibraryUsage)
                .where(
                    LibraryUsage.user_id == user_id,
                    LibraryUsage.library == name,
                    LibraryUsage.ended_at >= start,
                    LibraryUsage.started_at <= end,
                )
                .order_by(LibraryUsage.started_at)
                .execution_options(populate_existing=True)
            )
        )
        if overlap:
            first, *merged = overlap
            first.started_at = min(start, as_utc(first.started_at))
            first.ended_at = max(end, *(as_utc(row.ended_at) for row in overlap))
            for duplicate in merged:
                await db.delete(duplicate)
        else:
            db.add(
                LibraryUsage(
                    user_id=user_id, library=name, started_at=start, ended_at=end
                )
            )
    await db.flush()


async def prune_usage(db: AsyncSession, now: datetime) -> None:
    await db.execute(
        delete(LibraryUsage).where(LibraryUsage.ended_at < now - RETENTION)
    )
