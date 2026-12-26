"""Playback reports over history, with wall time only from confirmed intervals."""

import heapq
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from typing import cast
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.libraries.types.categories import category_for
from streamarr.modules.media.models.media import MediaItem, MediaType
from streamarr.modules.media.services.media_access import visible_items
from streamarr.modules.playback.models.viewing_history import (
    PlaybackSpan,
    ViewingHistory,
)
from streamarr.modules.playback.schemas.statistics import (
    Daily,
    Delivery,
    Distribution,
    Library,
    PlaybackReport,
    Ranked,
    RankedAccount,
    StatisticsQuery,
    Totals,
)
from streamarr.modules.playback.services.activity import utc
from streamarr.modules.users.models.user import User
from streamarr.modules.users.schemas.group import EffectivePermissions

_DIMENSIONS = (
    "method",
    "client",
    "display_resolution",
    "stream_resolution",
    "video_codec",
    "audio_codec",
    "network",
)


@dataclass
class _Bucket:
    plays: int = 0
    seconds: float = 0


def _whole_seconds(parts: dict[Library, float]) -> dict[Library, int]:
    """Allocate fractional seconds so stacked bars add up to the displayed total."""
    rounded = {key: int(value) for key, value in parts.items()}
    remainder = round(sum(parts.values())) - sum(rounded.values())
    if remainder:
        order = sorted(parts, key=lambda key: (rounded[key] - parts[key], key))
        for key in order[:remainder]:
            rounded[key] += 1
    return rounded


class _Breakdown:
    def __init__(self) -> None:
        self.parts: dict[Library, _Bucket] = defaultdict(_Bucket)

    @property
    def plays(self) -> int:
        return sum(b.plays for b in self.parts.values())

    @property
    def seconds(self) -> float:
        return sum(b.seconds for b in self.parts.values())

    def libraries(self) -> dict[Library, Totals]:
        seconds = _whole_seconds({k: b.seconds for k, b in self.parts.items()})
        return {
            k: Totals(plays=b.plays, seconds=seconds[k]) for k, b in self.parts.items()
        }


@dataclass
class _Title(_Bucket):
    name: str = ""
    library: Library | None = None
    viewers: set[UUID] = field(default_factory=set)


def _library(row) -> Library | None:
    if row.media_type == MediaType.AUDIOBOOK_CHAPTERS or row.narrated:
        return "audiobooks"
    category = category_for(row.media_type)
    if not category or category == "PHOTOS":
        return None
    return cast(Library, category.lower())


def _events(start, now, owner):
    # Exclude unconfirmed samples from the join. A real play recorded by an
    # older client still counts, but contributes no estimated time or codecs.
    h, s, m = ViewingHistory, PlaybackSpan, MediaItem
    event_time = func.coalesce(s.started_at, h.last_watched_at)
    narrated = case(
        (
            m.media_type == MediaType.BOOKS,
            or_(
                m.extra_data["is_audiobook"].as_string().in_(["true", "1"]),
                m.extra_data["format"].as_string().in_(["audiobook", "mp3_audiobook"]),
                h.extra_data.contains('"audio:'),
            ),
        ),
        else_=False,
    )
    query = (
        select(
            h.guid.label("play"),
            h.media_item_guid.label("title_id"),
            h.user_guid,
            h.is_completed,
            h.last_watched_at,
            m.media_type,
            m.title,
            narrated.label("narrated"),
            s.started_at,
            s.ended_at,
            s.connection,
            *(getattr(s, key) for key in _DIMENSIONS),
        )
        .select_from(h)
        .join(m, m.guid == h.media_item_guid)
        .outerjoin(
            s,
            and_(
                s.history_guid == h.guid,
                s.ended_at > s.started_at,
                s.ended_at > start,
                s.started_at < now,
            ),
        )
        .where(
            or_(
                s.started_at.is_not(None),
                and_(
                    h.last_watched_at >= start,
                    h.last_watched_at <= now,
                    or_(
                        h.progress_seconds > 0,
                        h.progress_percentage > 0,
                        h.is_completed.is_(True),
                    ),
                ),
            )
        )
        .order_by(event_time)
        .execution_options(yield_per=512)
    )
    return query.where(h.user_guid == owner) if owner is not None else query


class _Delivery:
    def __init__(self) -> None:
        self.durations: dict[Library, float] = defaultdict(float)
        self.dimensions: dict[str, dict[str, dict[Library, float]]] = defaultdict(
            lambda: defaultdict(lambda: defaultdict(float))
        )

    def add(self, row, library: Library, duration: float) -> None:
        self.durations[library] += duration
        for key in _DIMENSIONS:
            value = getattr(row, key)
            if value:
                self.dimensions[key][value][library] += duration

    def report(self, route: str) -> Delivery:
        return Delivery(
            connection=route,
            seconds=round(sum(self.durations.values())),
            library_seconds=_whole_seconds(self.durations),
            dimensions={
                key: [
                    Distribution(
                        value=name,
                        seconds=round(sum(parts.values())),
                        library_seconds=_whole_seconds(parts),
                    )
                    for name, parts in heapq.nlargest(
                        12, values.items(), key=lambda pair: sum(pair[1].values())
                    )
                ]
                for key, values in self.dimensions.items()
            },
        )


class _Report:
    def __init__(self, query: StatisticsQuery, now: datetime):
        self.query = query
        self.zone = ZoneInfo(query.timezone)
        self.now = utc(now)
        days = query.days or 30
        first = self.local_date(self.now) - timedelta(days=days - 1)
        self.start = self.midnight(first)
        self.daily = {first + timedelta(days=i): _Breakdown() for i in range(days)}
        self.activity: dict[Library, list[list[int]]] = defaultdict(
            lambda: [[0] * 24 for _ in range(7)]
        )
        self.total = _Breakdown()
        self.people: dict[UUID, _Breakdown] = defaultdict(_Breakdown)
        self.titles: dict[UUID, _Title] = {}
        self.delivery: dict[str, _Delivery] = defaultdict(_Delivery)
        self.seen: set[UUID] = set()
        self.measured = 0
        self.completed = 0
        self.peak = 0
        self.ends: list[datetime] = []

    def local_date(self, when: datetime) -> date:
        return when.astimezone(self.zone).date()

    def midnight(self, day: date) -> datetime:
        return datetime.combine(day, time.min, tzinfo=self.zone).astimezone(UTC)

    def add(self, row) -> None:
        library = _library(row)
        if not library or self.query.library and self.query.library != library:
            return
        start = max(self.start, utc(row.started_at or row.last_watched_at))
        if row.title_id not in self.titles:
            self.titles[row.title_id] = _Title(name=row.title, library=library)
        title = self.titles[row.title_id]
        totals = (
            title,
            self.people[row.user_guid].parts[library],
            self.total.parts[library],
        )
        if row.play not in self.seen:
            # One entry per run, even after pauses and network or codec changes.
            self.seen.add(row.play)
            self.completed += int(row.is_completed)
            self.measured += int(row.started_at is not None)
            when = start.astimezone(self.zone)
            self.daily[when.date()].parts[library].plays += 1
            self.activity[library][when.weekday()][when.hour] += 1
            title.viewers.add(row.user_guid)
            for bucket in totals:
                bucket.plays += 1
        if row.ended_at is not None:
            end = min(self.now, utc(row.ended_at))
            seconds = (end - start).total_seconds()
            for bucket in totals:
                bucket.seconds += seconds
            self.delivery["all"].add(row, library, seconds)
            self.delivery[row.connection or "unknown"].add(row, library, seconds)
            self._interval(start, end, library)

    def _interval(self, start: datetime, end: datetime, library: Library) -> None:
        # The query is ordered by start. Only concurrent ends need to stay in memory.
        while self.ends and self.ends[0] <= start:
            heapq.heappop(self.ends)
        heapq.heappush(self.ends, end)
        self.peak = max(self.peak, len(self.ends))
        while start < end:
            day = self.local_date(start)
            boundary = min(end, self.midnight(day + timedelta(days=1)))
            self.daily[day].parts[library].seconds += (boundary - start).total_seconds()
            start = boundary

    def popular(self, server: bool) -> list[Ranked]:
        top = sorted(
            self.titles.items(),
            key=lambda pair: (
                -len(pair[1].viewers),
                -pair[1].plays,
                -pair[1].seconds,
                pair[1].name,
            ),
        )[:10]
        return [
            Ranked(
                guid=guid,
                name=b.name,
                library=b.library,
                viewers=len(b.viewers) if server else 0,
                plays=b.plays,
                seconds=round(b.seconds),
            )
            for guid, b in top
        ]

    async def top_users(self, db: AsyncSession) -> list[RankedAccount]:
        top = sorted(
            self.people,
            key=lambda uid: (
                -self.people[uid].seconds,
                -self.people[uid].plays,
                uid,
            ),
        )[:10]
        if not top:
            return []
        rows = await db.execute(
            select(
                User.guid, User.preferred_username, User.first_name, User.last_name
            ).where(User.guid.in_(top))
        )
        names = {
            guid: alias or f"{first} {last}".strip()
            for guid, alias, first, last in rows
        }
        return [
            RankedAccount(
                libraries=self.people[uid].libraries(),
                guid=uid,
                name=names[uid],
                plays=self.people[uid].plays,
                seconds=round(self.people[uid].seconds),
            )
            for uid in top
            if uid in names
        ]

    async def build(self, db: AsyncSession, server: bool) -> PlaybackReport:
        return PlaybackReport(
            timezone=self.query.timezone,
            plays=len(self.seen),
            titles=len(self.titles),
            seconds=round(self.total.seconds),
            active_days=sum(bool(b.plays or b.seconds) for b in self.daily.values()),
            completed=self.completed,
            measured_plays=self.measured,
            peak=self.peak,
            timeline=[
                Daily(
                    date=day,
                    plays=b.plays,
                    seconds=round(b.seconds),
                    libraries=b.libraries(),
                )
                for day, b in self.daily.items()
            ],
            activity=[
                [sum(grid[d][h] for grid in self.activity.values()) for h in range(24)]
                for d in range(7)
            ],
            activity_by_library=dict(self.activity),
            libraries=self.total.libraries(),
            popular=self.popular(server),
            delivery=[d.report(route) for route, d in self.delivery.items()],
            users=len(self.people) if server else None,
            top_users=await self.top_users(db) if server else None,
        )


async def playback_statistics(
    db: AsyncSession,
    params: StatisticsQuery,
    *,
    owner: UUID | None,
    viewer: User,
    permissions: EffectivePermissions | None = None,
    now: datetime | None = None,
) -> PlaybackReport:
    report = _Report(params, now or datetime.now(UTC))
    query = _events(report.start, report.now, owner)
    if not viewer.is_superuser:
        if viewer.guid != owner or permissions is None:
            raise PermissionError("Administrator access required")
        query = visible_items(query, viewer, permissions)
    rows = await db.stream(query)
    async for row in rows:
        report.add(row)
    return await report.build(db, server=owner is None)
