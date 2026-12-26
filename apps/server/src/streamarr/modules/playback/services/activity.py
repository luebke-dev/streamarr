"""Measure server-observed intervals, never absolute media positions."""

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.playback.models.viewing_history import (
    PlaybackSpan,
    ViewingHistory,
)
from streamarr.modules.playback.schemas.activity import PlaybackSample

# Players report every 30 s. Allow one missed heartbeat plus scheduling jitter.
MAX_GAP_SECONDS = 75


def utc(value: datetime) -> datetime:
    # SQLite drops offsets. All server timestamps are written in UTC.
    return value.astimezone(UTC) if value.tzinfo else value.replace(tzinfo=UTC)


def _continuous(span: PlaybackSpan, now: datetime, position: int) -> bool:
    if span.last_position is None:
        return False
    elapsed = (now - utc(span.ended_at)).total_seconds()
    delta = position - span.last_position
    # Allow variable playback speed and integer position rounding. Seeking,
    # stalled players and time spent parked must not inflate active time.
    return (
        0 < elapsed <= MAX_GAP_SECONDS
        and 0 < delta <= 4 * elapsed + 2
        and elapsed <= 4 * delta + 2
    )


async def record_activity(
    db: AsyncSession,
    history: ViewingHistory,
    sample: PlaybackSample,
    *,
    now: datetime,
    position: int,
    event: str,
) -> None:
    """The caller holds the history lock and commits this with resume state."""
    span = await db.scalar(
        select(PlaybackSpan)
        .where(
            PlaybackSpan.history_guid == history.guid,
            PlaybackSpan.last_position.is_not(None),
        )
        .order_by(PlaybackSpan.ended_at.desc())
        .limit(1)
    )
    terminal = event in {"pause", "stop", "finish"}
    details = sample.model_dump()
    if span is not None:
        if now < utc(span.ended_at):
            return
        if event not in {"start", "resume", "seek"} and _continuous(
            span, now, position
        ):
            span.ended_at = now
            if all(getattr(span, key) == value for key, value in details.items()):
                span.last_position = None if terminal else position
                return
        if span.started_at == span.ended_at:
            # Drop unconfirmed starts, including rapid seeks before first progress.
            await db.delete(span)
        else:
            span.last_position = None
    if not terminal:
        db.add(
            PlaybackSpan(
                history_guid=history.guid,
                started_at=now,
                ended_at=now,
                last_position=position,
                **details,
            )
        )
