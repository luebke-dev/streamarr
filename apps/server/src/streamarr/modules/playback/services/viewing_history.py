"""
Viewing History Service

Tracks and manages user viewing progress across media items.
"""

import json
import logging
import math
import uuid
from collections import defaultdict
from collections.abc import Callable

from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, joinedload, selectinload

from streamarr.modules.devices.models.device import Device
from streamarr.modules.libraries.services.library import MEDIA_ITEM_LOAD_OPTIONS
from streamarr.modules.media.models.media import MediaItem, MediaType
from streamarr.modules.media.services.media_access import visible_items
from streamarr.modules.media.services.media_hierarchy import (
    SHOW,
    hierarchy_labels,
    is_show_tree,
    season_number,
    show_level,
)
from streamarr.modules.playback.models.viewing_history import ViewingHistory
from streamarr.modules.playback.services.show_resume import select_next_episode
from streamarr.modules.users.models.friendship import Friendship, FriendshipStatus
from streamarr.modules.users.models.user import User
from streamarr.modules.users.schemas.group import EffectivePermissions


def _episode_filter():
    """Match explicit episodes and legacy SHOWS rows below a season."""
    return or_(
        MediaItem.media_type == MediaType.EPISODES,
        and_(
            MediaItem.media_type == MediaType.SHOWS,
            MediaItem.parent.has(MediaItem.parent_guid.isnot(None)),
        ),
    )


def _history_type(content_type: str | None):
    """Use one type filter for complete history and the continue row."""
    if content_type in {"episode", "episodes"}:
        return _episode_filter()
    groups = {
        "movie": (MediaType.MOVIES,),
        "game": (MediaType.GAMES,),
        "music": (MediaType.SONGS,),
        "book": (MediaType.BOOKS, MediaType.AUDIOBOOK_CHAPTERS),
    }
    kind = (content_type or "").lower().removesuffix("s")
    if kind == "song":
        kind = "music"
    return MediaItem.media_type.in_(groups[kind]) if kind in groups else None


def _in_progress():
    # A game has no duration but can still be continued.
    return and_(
        ViewingHistory.is_completed.is_(False),
        or_(
            ViewingHistory.progress_percentage > 0,
            ViewingHistory.media_item.has(MediaItem.media_type == MediaType.GAMES),
        ),
    )


async def _enqueue_rec_rebuilds_for_watcher_and_friends(
    db: AsyncSession, user_guid: uuid.UUID
) -> None:
    """Fire rebuild_user_recommendations for the watcher and all accepted
    friends so their rec:friends_watching:* lists refresh on the next
    on-demand rebuild (Redis-debounced 5 min)."""
    try:
        from streamarr.modules.recommendations.tasks import rebuild_user_recommendations

        targets: set[str] = {str(user_guid)}
        friend_q = await db.execute(
            select(
                case(
                    (Friendship.requester_id == user_guid, Friendship.addressee_id),
                    else_=Friendship.requester_id,
                )
            ).where(
                Friendship.status == FriendshipStatus.accepted,
                or_(
                    Friendship.requester_id == user_guid,
                    Friendship.addressee_id == user_guid,
                ),
            )
        )
        for (friend_guid,) in friend_q.all():
            targets.add(str(friend_guid))

        for target in targets:
            await rebuild_user_recommendations.kiq(target)
    except Exception as e:
        logging.getLogger(__name__).warning(
            "Failed to enqueue rec rebuilds for %s: %s", user_guid, e
        )


logger = logging.getLogger(__name__)

# Thresholds for auto-completion detection
COMPLETION_THRESHOLD = 90.0
UNCOMPLETE_THRESHOLD = 85.0

# Eager-loads for viewing history queries. The MediaItem branches reuse the
# canonical shape from services/library so all serializers see the same
# relationships pre-fetched (skipping any of these returns 500 with a
# MissingGreenlet because Pydantic model_validate runs outside the session).

_MEDIA_ITEM_LOAD_OPTIONS = (
    selectinload(ViewingHistory.media_item).options(*MEDIA_ITEM_LOAD_OPTIONS),
    selectinload(ViewingHistory.media_item)
    .selectinload(MediaItem.parent)
    .selectinload(MediaItem.parent),
)


def _extract_episode_hierarchy(media_item: MediaItem | None) -> dict:
    """Extract content type and episode hierarchy info from a media item."""
    result = {
        "content_type": "movie",
        "movie_guid": None,
        "episode_guid": None,
        "show_title": None,
        "season_number": None,
        "episode_number": None,
    }

    if not media_item:
        return result

    if media_item.media_type == MediaType.MOVIES:
        result["content_type"] = "movie"
        result["movie_guid"] = media_item.guid
        return result

    if not is_show_tree(media_item.media_type):
        result["content_type"] = media_item.media_type.value.lower()
        result["movie_guid"] = media_item.guid
        return result

    parent = media_item.parent
    if show_level(media_item, parent) == SHOW:
        result["content_type"] = media_item.media_type.value.lower()
        result["movie_guid"] = media_item.guid
        return result

    result["content_type"] = "episode"
    result["episode_guid"] = media_item.guid
    result.update(hierarchy_labels(media_item, parent, getattr(parent, "parent", None)))
    return result


def _clamp_progress(progress_seconds: float, duration_seconds: float | None) -> float:
    """Keep a stored position inside the media.

    A client reporting a position past the end used to be persisted verbatim
    (Snowfall S03E07: 6574 s for a 2752 s file, because the player added the
    resume offset twice). Resume then sought beyond the end, the file ended
    immediately and the episode appeared to play again - so bad data here breaks
    playback, not just a progress bar.
    """
    try:
        position = float(progress_seconds)
    except (TypeError, ValueError):
        return 0.0

    if position < 0:
        return 0.0
    if duration_seconds and duration_seconds > 0:
        return min(position, float(duration_seconds))
    return position


def _calculate_progress(
    progress_seconds: float, duration_seconds: float | None
) -> tuple[float, bool]:
    """Calculate progress percentage and completion status.
    Returns (progress_percentage, is_completed).
    """
    if not duration_seconds or duration_seconds <= 0:
        return 0.0, False
    pct = min(100.0, (progress_seconds / duration_seconds) * 100.0)
    return pct, pct >= COMPLETION_THRESHOLD


def _apply_progress(
    history: ViewingHistory, percentage: float | None, *, is_new: bool
) -> None:
    """Explicit progress (e.g. book pages) takes precedence over elapsed time."""
    if percentage is not None:
        history.progress_percentage = percentage
        history.is_completed = percentage >= COMPLETION_THRESHOLD
        return
    if not is_new and not (history.duration_seconds and history.duration_seconds > 0):
        return
    pct, completed = _calculate_progress(
        history.progress_seconds, history.duration_seconds
    )
    history.progress_percentage = pct
    if is_new or completed or pct < UNCOMPLETE_THRESHOLD:
        history.is_completed = completed


def _load_history_extra_data(history: ViewingHistory | None) -> dict:
    """Parse a history row's JSON ``extra_data`` into a dict (empty if absent)."""
    if not history or not history.extra_data:
        return {}
    try:
        data = json.loads(history.extra_data)
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def get_playback_preferences(history: ViewingHistory | None) -> dict:
    """The ``playback_preferences`` sub-dict stored in a history row's extra data."""
    extra_data = _load_history_extra_data(history)
    raw_preferences = extra_data.get("playback_preferences")
    return raw_preferences if isinstance(raw_preferences, dict) else {}


class ViewingHistoryService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_paginated(
        self,
        user: User,
        permissions: EffectivePermissions,
        content_guid: uuid.UUID | None = None,
        page: int = 1,
        per_page: int = 20,
        *,
        content_type: str | None = None,
        status: str | None = None,
    ) -> dict:
        """Filter before pagination so the result count and every page agree."""
        skip = (page - 1) * per_page
        base = (
            select(ViewingHistory)
            .join(ViewingHistory.media_item)
            .where(ViewingHistory.user_guid == user.guid)
        )
        base = visible_items(base, user, permissions)
        if content_guid:
            base = base.where(ViewingHistory.media_item_guid == content_guid)
        kind = _history_type(content_type)
        if kind is not None:
            base = base.where(kind)
        if status == "completed":
            base = base.where(ViewingHistory.is_completed.is_(True))
        elif status == "in_progress":
            base = base.where(_in_progress())
        query = base.options(*_MEDIA_ITEM_LOAD_OPTIONS).order_by(
            ViewingHistory.last_watched_at.desc(), ViewingHistory.guid.desc()
        )
        total = (
            await self.db.scalar(
                base.with_only_columns(func.count(ViewingHistory.guid))
            )
            or 0
        )
        total_pages = math.ceil(total / per_page) if total > 0 else 1

        result = await self.db.execute(query.offset(skip).limit(per_page))
        return {
            "items": result.scalars().all(),
            "total": total,
            "page": page,
            "per_page": per_page,
            "total_pages": total_pages,
        }

    async def create_or_update(
        self,
        user_guid: uuid.UUID,
        media_item_guid: uuid.UUID,
        progress_seconds: float,
        duration_seconds: float | None = None,
        progress_percentage: float | None = None,
        extra_data: str | None | Callable[[ViewingHistory | None], str] = None,
    ) -> ViewingHistory:
        """Create or update viewing history for a media item.

        For books, `progress_percentage` can be set directly (page progress)
        and `extra_data` can store the EPUB CFI position.

        Raises ValueError with codes: "media_item_not_found"
        """
        media_item = await self.db.get(MediaItem, media_item_guid)
        if not media_item:
            logger.debug(
                "Media item not found for viewing history: media_item_guid=%s",
                media_item_guid,
            )
            raise ValueError("media_item_not_found")

        existing = await self.get_history_entry(user_guid, media_item_guid)
        history = existing or ViewingHistory(
            user_guid=user_guid, media_item_guid=media_item_guid
        )
        was_completed = bool(history.is_completed)
        if callable(extra_data):
            extra_data = extra_data(existing)
        if extra_data is not None:
            history.extra_data = extra_data
        if duration_seconds or existing is None:
            history.duration_seconds = duration_seconds
        history.progress_seconds = _clamp_progress(
            progress_seconds, history.duration_seconds
        )
        _apply_progress(history, progress_percentage, is_new=existing is None)
        if existing is None:
            self.db.add(history)
        await self.db.commit()
        await self.db.refresh(history)
        if history.is_completed and not was_completed:
            await _enqueue_rec_rebuilds_for_watcher_and_friends(self.db, user_guid)
        return history

    async def start_game(
        self, user_guid: uuid.UUID, media_item_guid: uuid.UUID, reference: str
    ):
        """One resumable row per game. A new launch replaces its previous duration."""
        await self.create_or_update(
            user_guid=user_guid,
            media_item_guid=media_item_guid,
            progress_seconds=0,
            progress_percentage=0,
            extra_data=lambda row: json.dumps(
                {**_load_history_extra_data(row), "game_session": reference}
            ),
        )

    async def save_game_time(
        self,
        user_guid: uuid.UUID,
        media_item_guid: uuid.UUID,
        reference: str,
        elapsed: int,
    ) -> None:
        """A delayed heartbeat must not overwrite a newer launch or undo deletion."""
        row = await self.get_history_entry(user_guid, media_item_guid, lock=True)
        if (
            row
            and _load_history_extra_data(row).get("game_session", reference)
            == reference
        ):
            row.progress_seconds = max(row.progress_seconds, elapsed)
        await self.db.commit()

    async def update_playback_preferences(
        self,
        *,
        user_guid: uuid.UUID,
        media_item_guid: uuid.UUID,
        preference_updates: dict[str, object | None],
        history: ViewingHistory | None = None,
    ) -> ViewingHistory:
        """Persist per-item playback preferences on the user's history row.

        ``preference_updates`` maps a preference key to its new value; a value
        of ``None`` removes that key. Only the keys present in the mapping are
        touched. Creates the history row if it does not exist yet. Commits.
        """
        if history is None:
            history = await self.get_history_entry(user_guid, media_item_guid)
        if history is None:
            history = ViewingHistory(
                user_guid=user_guid,
                media_item_guid=media_item_guid,
                progress_seconds=0,
                duration_seconds=None,
                progress_percentage=0.0,
                is_completed=False,
            )
            self.db.add(history)

        extra_data = _load_history_extra_data(history)
        preferences = get_playback_preferences(history)

        for preference_key, value in preference_updates.items():
            if value is None:
                preferences.pop(preference_key, None)
            else:
                preferences[preference_key] = value

        if preferences:
            extra_data["playback_preferences"] = preferences
        else:
            extra_data.pop("playback_preferences", None)

        history.extra_data = json.dumps(extra_data) if extra_data else None
        await self.db.commit()
        await self.db.refresh(history)
        return history

    async def delete(self, user_guid: uuid.UUID, history_guid: uuid.UUID) -> None:
        """Delete a viewing history record.

        Raises ValueError with codes: "not_found"
        """
        query = select(ViewingHistory).where(
            ViewingHistory.guid == history_guid,
            ViewingHistory.user_guid == user_guid,
        )
        result = await self.db.execute(query)
        history = result.scalar_one_or_none()

        if not history:
            raise ValueError("not_found")

        await self.db.delete(history)
        await self.db.commit()

    async def get_continue_watching(
        self,
        user_guid: uuid.UUID,
        content_type: str | None = None,
        limit: int = 10,
    ) -> list[ViewingHistory]:
        """Get in-progress items for continue watching, deduplicated by show."""
        fetch_limit = limit * 10
        query = (
            select(ViewingHistory)
            .where(
                ViewingHistory.user_guid == user_guid,
                _in_progress(),
            )
            .options(*_MEDIA_ITEM_LOAD_OPTIONS)
            .order_by(ViewingHistory.last_watched_at.desc())
            .limit(fetch_limit)
        )

        kind = _history_type(content_type)
        if kind is not None:
            query = query.where(ViewingHistory.media_item.has(kind))

        result = await self.db.execute(query)
        history_items = result.scalars().all()

        # Deduplicate: one entry per show/movie
        deduplicated: list[ViewingHistory] = []
        seen_keys: set[uuid.UUID] = set()

        for item in history_items:
            if len(deduplicated) >= limit:
                break

            dedup_key = self._get_dedup_key(item)
            if dedup_key and dedup_key in seen_keys:
                continue
            if dedup_key:
                seen_keys.add(dedup_key)

            deduplicated.append(item)

        return deduplicated

    async def get_recently_watched(
        self, user_guid: uuid.UUID, limit: int = 10
    ) -> list[ViewingHistory]:
        """Get recently watched items for a user."""
        query = (
            select(ViewingHistory)
            .where(ViewingHistory.user_guid == user_guid)
            .options(*_MEDIA_ITEM_LOAD_OPTIONS)
            .order_by(ViewingHistory.last_watched_at.desc())
            .limit(limit)
        )
        result = await self.db.execute(query)
        return list(result.scalars().all())

    async def get_stats(self, user_guid: uuid.UUID) -> dict:
        """Get viewing statistics for a user."""
        total_watched = (
            await self.db.scalar(
                select(func.count(ViewingHistory.guid)).where(
                    ViewingHistory.user_guid == user_guid
                )
            )
            or 0
        )

        total_movies_watched = (
            await self.db.scalar(
                select(func.count(ViewingHistory.guid))
                .join(MediaItem)
                .where(
                    ViewingHistory.user_guid == user_guid,
                    MediaItem.media_type == MediaType.MOVIES,
                    ViewingHistory.is_completed == True,  # noqa: E712
                )
            )
            or 0
        )

        total_episodes_watched = (
            await self.db.scalar(
                select(func.count(ViewingHistory.guid))
                .join(MediaItem)
                .where(
                    ViewingHistory.user_guid == user_guid,
                    _episode_filter(),
                    ViewingHistory.is_completed == True,  # noqa: E712
                )
            )
            or 0
        )

        total_watch_time_seconds = (
            await self.db.scalar(
                select(func.sum(ViewingHistory.progress_seconds)).where(
                    ViewingHistory.user_guid == user_guid
                )
            )
            or 0
        )

        completed_content = (
            await self.db.scalar(
                select(func.count(ViewingHistory.guid)).where(
                    ViewingHistory.user_guid == user_guid,
                    ViewingHistory.is_completed == True,  # noqa: E712
                )
            )
            or 0
        )

        in_progress_content = (
            await self.db.scalar(
                select(func.count(ViewingHistory.guid)).where(
                    ViewingHistory.user_guid == user_guid,
                    ViewingHistory.is_completed == False,  # noqa: E712
                    ViewingHistory.progress_seconds > 0,
                )
            )
            or 0
        )

        return {
            "total_watched": total_watched,
            "total_movies_watched": total_movies_watched,
            "total_episodes_watched": total_episodes_watched,
            "total_watch_time_seconds": total_watch_time_seconds,
            "total_watch_time_hours": round(total_watch_time_seconds / 3600, 2),
            "completed_content": completed_content,
            "in_progress_content": in_progress_content,
        }

    @staticmethod
    def _get_dedup_key(item: ViewingHistory) -> uuid.UUID | None:
        """Get deduplication key: show guid for episodes, media_item_guid for others."""
        if not item.media_item:
            return None
        if item.media_item.parent_guid:
            season = item.media_item.parent
            if season and season.parent:
                return season.parent.guid
        return item.media_item_guid

    # ── Read helpers (moved out of the router; endpoints keep response building) ──

    async def get_user_device(
        self, user_guid: uuid.UUID, device_id: str
    ) -> Device | None:
        """Device owned by ``user_guid`` with the given client ``device_id``."""
        result = await self.db.execute(
            select(Device).where(
                Device.user_id == user_guid,
                Device.device_id == device_id,
            )
        )
        return result.scalar_one_or_none()

    async def list_top_level_shows(
        self, user, permissions, show_guid: uuid.UUID | None = None, limit: int = 20
    ) -> list[MediaItem]:
        """Top-level show items (optionally one show), title-ordered."""
        query = select(MediaItem).where(
            MediaItem.media_type == MediaType.SHOWS,
            MediaItem.parent_guid.is_(None),
        )
        if show_guid:
            query = query.where(MediaItem.guid == show_guid)
        query = (
            visible_items(query, user, permissions)
            .order_by(MediaItem.title, MediaItem.guid)
            .limit(limit)
        )
        result = await self.db.execute(query)
        return list(result.scalars().all())

    async def next_up_for_shows(
        self, user, permissions, shows: list[MediaItem], *, include_unwatched: bool
    ) -> list[tuple[MediaItem, MediaItem, int | None, str, int]]:
        """Load the sequence and progress in bulk, then only the selected episodes."""
        if not shows:
            return []
        season = aliased(MediaItem)
        query = (
            select(
                season.parent_guid.label("show_guid"),
                season.sequence_number,
                season.title,
                MediaItem.guid.label("episode_guid"),
                MediaItem.sequence_number.label("episode_number"),
                MediaItem.created_at,
                ViewingHistory.media_item_guid,
                ViewingHistory.progress_percentage,
                ViewingHistory.progress_seconds,
                ViewingHistory.is_completed,
            )
            .select_from(season)
            .join(MediaItem, MediaItem.parent_guid == season.guid)
            .outerjoin(
                ViewingHistory,
                and_(
                    ViewingHistory.user_guid == user.guid,
                    ViewingHistory.media_item_guid == MediaItem.guid,
                ),
            )
            .where(
                season.parent_guid.in_([show.guid for show in shows]),
                season.media_type.in_((MediaType.SHOWS, MediaType.SEASONS)),
                MediaItem.media_type.in_((MediaType.SHOWS, MediaType.EPISODES)),
            )
            .order_by(ViewingHistory.last_watched_at.desc())
        )
        query = visible_items(query, user, permissions, model=season)
        rows = await self.db.execute(visible_items(query, user, permissions))
        grouped = defaultdict(list)
        numbers = {}
        for row in rows:
            grouped[row.show_guid].append(row)
            numbers[row.episode_guid] = season_number(row)
        choices = []
        for show in shows:
            entries = grouped.get(show.guid)
            if not entries:
                continue
            ordered = sorted(
                entries,
                key=lambda row: (
                    numbers[row.episode_guid] or 0,
                    row.episode_number or 0,
                    row.created_at,
                    row.episode_guid,
                ),
            )
            target, action, seconds = select_next_episode(
                [row.episode_guid for row in ordered], entries, furthest_completed=True
            )
            if include_unwatched or action != "start":
                choices.append((show, target, action, seconds))
        if not choices:
            return []
        episodes = await self.db.scalars(
            select(MediaItem).where(
                MediaItem.guid.in_([choice[1] for choice in choices])
            )
        )
        by_id = {episode.guid: episode for episode in episodes}
        return [
            (show, by_id[target], numbers[target], action, seconds)
            for show, target, action, seconds in choices
            if target in by_id
        ]

    async def get_history_entry(
        self, user_guid: uuid.UUID, media_item_guid: uuid.UUID, *, lock: bool = False
    ) -> ViewingHistory | None:
        """The user's history row for a single item, or ``None``."""
        query = select(ViewingHistory).where(
            ViewingHistory.user_guid == user_guid,
            ViewingHistory.media_item_guid == media_item_guid,
        )
        if lock:
            query = query.with_for_update().execution_options(populate_existing=True)
        result = await self.db.execute(query)
        return result.scalar_one_or_none()

    async def list_recent_sessions(
        self, user_guid: uuid.UUID, limit: int
    ) -> list[ViewingHistory]:
        """Most-recently-updated history rows for the user (session source)."""
        result = await self.db.execute(
            select(ViewingHistory)
            .where(ViewingHistory.user_guid == user_guid)
            .options(
                joinedload(ViewingHistory.media_item).load_only(
                    MediaItem.title, MediaItem.media_type
                )
            )
            .order_by(ViewingHistory.updated_at.desc())
            .limit(limit)
        )
        return list(result.scalars().all())
