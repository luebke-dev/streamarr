"""Separate playthroughs from progress updates to one playback."""

import json
import uuid
from dataclasses import dataclass

from sqlalchemy import ColumnElement, case, func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from streamarr.modules.media.models.media import MediaItem, MediaType
from streamarr.modules.playback.models.viewing_history import ViewingHistory
from streamarr.shared.extra_data import load_extra_data

# Use the existing completion hysteresis for clients with no playback identifiers.
COMPLETION_THRESHOLD = 90.0
UNCOMPLETE_THRESHOLD = 85.0


def play_context_guid(parent):
    """Use the same series and album identities for Continue and server trends."""
    episode = MediaItem.media_type.in_((MediaType.SHOWS, MediaType.EPISODES))
    song = MediaItem.media_type == MediaType.SONGS
    # Typed episodes may belong directly to a show. A legacy SHOWS child
    # at that depth is a season, not a playable episode.
    return case(
        (episode & parent.parent_guid.isnot(None), parent.parent_guid),
        (MediaItem.media_type == MediaType.EPISODES, parent.guid),
        # Untagged tracks can sit under a scanner placeholder or the artist
        # directly. Never merge unrelated albums just because titles match.
        (
            song
            & (parent.media_type == MediaType.ALBUMS)
            & func.lower(func.trim(parent.title)).in_(("", "unknown album")),
            parent.parent_guid,
        ),
        (
            song & parent.media_type.in_((MediaType.ALBUMS, MediaType.ARTISTS)),
            parent.guid,
        ),
    )


def playback_key(session: str | None) -> uuid.UUID | None:
    """Compare opaque player and game references without indexing raw session data."""
    if not session:
        return None
    return uuid.uuid5(uuid.NAMESPACE_URL, "streamarr:play:" + session)


@dataclass(frozen=True, slots=True)
class PlaybackEvent:
    playback_id: uuid.UUID | None = None
    kind: str = "progress"
    from_start: bool = False

    def starts_another(self, current: ViewingHistory, percent: float) -> bool:
        if self.kind in {"manual", "pause", "resume", "seek", "stop"}:
            return False
        if self.playback_id and self.playback_id == current.playback_id:
            return False
        if self.kind == "game":
            return bool(current.progress_seconds or current.playback_id)
        if self.playback_id and self.from_start:
            # Even a short song may emit only an end event before it loops.
            return current.is_completed or current.progress_seconds > 0
        # A new device can resume the same run with a different streaming ID.
        return current.is_completed and percent < UNCOMPLETE_THRESHOLD


async def lock_history(
    db: AsyncSession, user_guid: uuid.UUID, media_guid: uuid.UUID
) -> None:
    """Serialize writers even on the first update, before a row exists to lock."""
    if db.get_bind().dialect.name == "postgresql":
        await db.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": f"playback:{user_guid}:{media_guid}"},
        )


async def writable_history(
    db: AsyncSession,
    user_guid: uuid.UUID,
    media_guid: uuid.UUID,
    event: PlaybackEvent,
    seconds: float,
    duration: float | None,
    percentage: float | None,
) -> ViewingHistory | None:
    """Return a current row, a retired one for a late event, or None for a first play."""
    await lock_history(db, user_guid, media_guid)
    target: ColumnElement[bool] = ViewingHistory.is_current.is_(True)
    if event.playback_id:
        target = or_(target, ViewingHistory.playback_id == event.playback_id)
    rows = await db.scalars(
        select(ViewingHistory)
        .where(
            ViewingHistory.user_guid == user_guid,
            ViewingHistory.media_item_guid == media_guid,
            target,
        )
        .order_by(ViewingHistory.is_current)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    current = rows.first()
    if not current or not current.is_current:
        return current

    if event.kind == "game" and current.playback_id is None:
        # A session already running at upgrade has its raw reference in extra_data.
        reference = load_extra_data(current).get("game_session")
        if isinstance(reference, str):
            current.playback_id = playback_key(reference)
    length = duration or current.duration_seconds
    percent = (
        percentage
        if percentage is not None
        else (100 * seconds / length if length else 0)
    )
    if not event.starts_another(current, percent):
        if event.playback_id and event.kind not in {"pause", "stop"}:
            current.playback_id = event.playback_id
        return current

    current.is_current = False
    # SQLAlchemy's onupdate timestamps otherwise move every replayed item to today.
    flag_modified(current, "last_watched_at")
    flag_modified(current, "updated_at")
    await db.flush()
    extra = load_extra_data(current)
    keep = {
        key: extra[key] for key in ("playback_preferences", "marks") if key in extra
    }
    return ViewingHistory(
        user_guid=user_guid,
        media_item_guid=media_guid,
        playback_id=event.playback_id,
        duration_seconds=length,
        extra_data=json.dumps(keep) if keep else None,
    )
