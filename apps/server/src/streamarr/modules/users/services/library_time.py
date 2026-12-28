"""Evaluate per-library wall-clock schedules against elapsed time in UTC."""

from collections import defaultdict
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from math import ceil
from zoneinfo import ZoneInfo

from streamarr.modules.users.schemas.library_rules import (
    LibraryTime,
    RemainingBudget,
    RuleSource,
    TimeStatus,
    UsageBudget,
)

Interval = tuple[datetime, datetime]
Schedule = tuple[tuple[int, int, int], ...]
DAY = 1440
WEEK = 7 * DAY


class ServerTime(LibraryTime):
    """Server ceilings stay in force through overrides and temporary extensions."""


def effective_times(sources: list[RuleSource]) -> dict[str, list[LibraryTime]]:
    """One direct schedule replaces all group timing for this library only."""
    server: dict[str, LibraryTime] = {}
    group: dict[str, list[LibraryTime]] = defaultdict(list)
    personal: dict[str, list[LibraryTime]] = {}
    for source in sources:
        for name, rule in source.rules.items():
            if rule.time is None:
                continue
            if source.server:
                server[name] = ServerTime.model_validate(rule.time.model_dump())
            elif source.individual:
                personal[name] = [rule.time]
            else:
                group[name].append(rule.time)
    result = group | personal
    for key, ceiling in server.items():
        result.setdefault(key, []).append(ceiling)
    return {
        name: times
        for name, times in result.items()
        if any(t.windows or t.budgets for t in times)
    }


def _minute(value: str) -> int:
    return int(value[:2]) * 60 + int(value[3:])


@lru_cache(maxsize=256)
def _week(windows: Schedule) -> bytes:
    mask = bytearray(WEEK)
    for day, start, end in windows:
        length = end - start if end > start else DAY + end - start
        begin = day * DAY + start
        for minute in range(begin, begin + length):
            mask[minute % WEEK] = 1
    return bytes(mask)


@lru_cache(maxsize=512)
def _next_close(zone: str, windows: Schedule, minute: int) -> int | None:
    # Walk real UTC minutes. This visits both folds in autumn and never invents
    # a minute in a DST gap. Cache once per schedule, not once per title.
    mask = _week(windows)
    if 0 not in mask:
        return None
    local = ZoneInfo(zone)
    for step in range(2 * WEEK + DAY):
        wall = datetime.fromtimestamp((minute + step) * 60, local)
        if not mask[wall.weekday() * DAY + wall.hour * 60 + wall.minute]:
            return (minute + step) * 60
    return None


def window_remaining(schedule: LibraryTime, now: datetime) -> int | None:
    if not schedule.windows:
        return None
    key = tuple(
        (day, _minute(window.start), _minute(window.end))
        for window in schedule.windows
        for day in window.days
    )
    end = _next_close(schedule.timezone, key, int(now.timestamp() // 60))
    return None if end is None else max(0, ceil(end - now.timestamp()))


def period_bounds(
    budget: UsageBudget, now: datetime, timezone: str
) -> tuple[datetime, datetime | None]:
    if budget.period_minutes is not None:
        return now - timedelta(minutes=budget.period_minutes), None
    start = now.astimezone(ZoneInfo(timezone)).replace(
        hour=0, minute=0, second=0, microsecond=0, fold=0
    )
    if budget.period == "month":
        start = start.replace(day=1)
        end = (start + timedelta(days=32)).replace(day=1)
    elif budget.period == "week":
        start -= timedelta(days=start.weekday())
        end = start + timedelta(days=7)
    else:
        end = start + timedelta(days=1)
    return start.astimezone(UTC), end.astimezone(UTC)


def elapsed(intervals: Iterable[Interval], start: datetime, now: datetime) -> float:
    """Union overlapping devices. A minute of split screen costs one minute."""
    total = 0.0
    cursor = start
    for begin, end in sorted(intervals):
        begin = max(cursor, begin)
        end = min(now, end)
        if end > begin:
            total += (end - begin).total_seconds()
            cursor = end
    return total


def time_status(
    schedules: list[LibraryTime],
    now: datetime,
    usage: list[Interval],
    *,
    extra: tuple[datetime, datetime, int, int] | None = None,
    outside_until: datetime | None = None,
) -> TimeStatus:
    """Intersect clocks first. An exception affects exactly one of the two limits."""
    windows: list[int] = []
    budgets: list[RemainingBudget] = []
    hard_window = None
    caps = []
    for clock in schedules:
        close = window_remaining(clock, now)
        if isinstance(clock, ServerTime):
            hard_window = close
        if close is not None:
            windows.append(close)
        for budget in clock.budgets:
            start, end = period_bounds(budget, now, clock.timezone)
            seconds_left = max(
                0, ceil(budget.minutes * 60 - elapsed(usage, start, now))
            )
            if isinstance(clock, ServerTime):
                caps.append(seconds_left)
            budgets.append(
                RemainingBudget(
                    period=budget.period,
                    minutes=budget.minutes,
                    period_minutes=budget.period_minutes,
                    remaining_seconds=seconds_left,
                    resets_at=end.isoformat() if end else None,
                )
            )
    window = min(windows, default=None)
    budget_left = min((b.remaining_seconds for b in budgets), default=None)
    hard_budget = min(caps, default=None)
    budget_base = budget_left
    bonus = 0
    if budget_left is not None and extra is not None:
        started, until, initial, seconds = extra
        if started <= now < until:
            # Base allowance is always consumed first. A second device or
            # switching titles must never turn approved minutes into a new pot.
            remaining = initial + seconds - elapsed(usage, started, now)
            bonus = max(0, ceil(remaining) - budget_left)
            budget_left += bonus
    if window is not None and outside_until and outside_until > now:
        window = max(window, ceil((outside_until - now).total_seconds()))
    boundaries = []
    if (
        hard_budget is not None
        and budget_left is not None
        and budget_left >= hard_budget
    ):
        budget_left = hard_budget
        bonus = hard_budget - (budget_base or 0)
        boundaries.append("budget_exhausted")
    if hard_window is not None and window is not None and window >= hard_window:
        window = hard_window
        if outside_until:
            outside_until = min(outside_until, now + timedelta(seconds=hard_window))
        boundaries.append("outside_hours")
    left = min((n for n in (window, budget_left) if n is not None), default=None)
    return TimeStatus(
        allowed=left != 0,
        server_limits=boundaries,
        remaining_seconds=left,
        budgets=budgets,
        window_remaining_seconds=window,
        budget_remaining_seconds=budget_left,
        extra_seconds=bonus,
        extra_until=extra[1].isoformat() if extra and bonus else None,
        window_until=outside_until.isoformat()
        if outside_until and outside_until > now and window is not None
        else None,
        reason="outside_hours"
        if window == 0
        else "budget_exhausted"
        if budget_left == 0
        else None,
    )
