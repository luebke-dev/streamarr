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
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import NamedTuple

from sqlalchemy import ColumnElement, and_, case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, joinedload, selectinload

from streamarr.modules.devices.models.device import Device
from streamarr.modules.libraries.services.library import MEDIA_ITEM_LOAD_OPTIONS
from streamarr.modules.media.models.media import MediaItem, MediaType
from streamarr.modules.media.services.media_access import visible_items
from streamarr.modules.media.services.media_hierarchy import (
    SHOW,
    episode_clause,
    hierarchy_labels,
    is_show_tree,
    season_number,
    show_level,
)
from streamarr.modules.playback.models.viewing_history import ViewingHistory
from streamarr.modules.playback.schemas.activity import PlaybackSample
from streamarr.modules.playback.services.activity import record_activity
from streamarr.modules.playback.services.playthroughs import (
    COMPLETION_THRESHOLD,
    UNCOMPLETE_THRESHOLD,
    PlaybackEvent,
    lock_history,
    playback_key,
    writable_history,
)
from streamarr.modules.playback.services.show_resume import select_next_episode
from streamarr.modules.users.models.friendship import Friendship, FriendshipStatus
from streamarr.modules.users.models.user import User
from streamarr.modules.users.schemas.group import EffectivePermissions
from streamarr.shared.extra_data import load_extra_data


class ContinueTarget(NamedTuple):
    guid: uuid.UUID
    last_watched_at: datetime
    history: ViewingHistory | None
    context_guid: uuid.UUID | None


@dataclass(slots=True)
class Continuation:
    """An unstarted follow-up has activity from its show, but no history of its own."""

    media_item: MediaItem
    last_watched_at: datetime
    history: ViewingHistory | None
    context_guid: uuid.UUID | None = None

    @property
    def music_context(self) -> MediaItem | None:
        """Use the same parent that won the ranking, leaving the playable song intact."""
        if self.media_item.media_type != MediaType.SONGS or not self.context_guid:
            return None
        parent = self.media_item.parent
        if parent and parent.guid != self.context_guid:
            parent = parent.parent
        if (
            parent
            and parent.guid == self.context_guid
            and parent.media_type in (MediaType.ALBUMS, MediaType.ARTISTS)
        ):
            return parent
        return None


class _EpisodeChoice(NamedTuple):
    guid: uuid.UUID
    season: int | None
    action: str
    seconds: int


def _history_filter(content_type: str | None):
    """Resolve the same aliases and filters for full history and the continue row."""
    kind = (content_type or "").lower().removesuffix("s")
    if kind == "episode":
        return kind, episode_clause()
    groups = {
        "movie": (MediaType.MOVIES,),
        "game": (MediaType.GAMES,),
        "music": (MediaType.SONGS,),
        "book": (MediaType.BOOKS, MediaType.AUDIOBOOK_CHAPTERS),
    }
    if kind == "song":
        kind = "music"
    if kind not in groups:
        return None, None
    return kind, MediaItem.media_type.in_(groups[kind])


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


def get_playback_preferences(history: ViewingHistory | None) -> dict:
    """The ``playback_preferences`` sub-dict stored in a history row's extra data."""
    extra_data = load_extra_data(history)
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
        current_only: bool = False,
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
        if current_only:
            base = base.where(ViewingHistory.is_current.is_(True))
        _, type_filter = _history_filter(content_type)
        if type_filter is not None:
            base = base.where(type_filter)
        if status == "completed":
            base = base.where(ViewingHistory.is_completed.is_(True))
        elif status == "in_progress":
            base = base.where(ViewingHistory.is_current.is_(True), _in_progress())
        query = base.options(*_MEDIA_ITEM_LOAD_OPTIONS).order_by(
            ViewingHistory.last_watched_at.desc(),
            ViewingHistory.is_current.desc(),
            ViewingHistory.created_at.desc(),
            ViewingHistory.guid.desc(),
        )
        total = (
            await self.db.scalar(
                base.with_only_columns(func.count(ViewingHistory.guid))
            )
            or 0
        )
        total_pages = math.ceil(total / per_page) if total > 0 else 1

        result = await self.db.execute(query.offset(skip).limit(per_page))
        items = list(result.scalars())
        plays = {} if current_only else await self._play_numbers(user.guid, items)
        return {
            "items": items,
            "plays": plays,
            "total": total,
            "page": page,
            "per_page": per_page,
            "total_pages": total_pages,
        }

    async def _play_numbers(
        self, user_guid: uuid.UUID, items: list[ViewingHistory]
    ) -> dict:
        """Rank across pages and filters, scoped to only this listener and these titles."""
        if not items:
            return {}
        h = ViewingHistory
        rows = await self.db.execute(
            select(
                h.guid,
                func.row_number().over(
                    partition_by=h.media_item_guid,
                    order_by=(h.last_watched_at, h.is_current, h.created_at, h.guid),
                ),
                func.count().over(partition_by=h.media_item_guid),
            ).where(
                h.user_guid == user_guid,
                h.media_item_guid.in_({item.media_item_guid for item in items}),
            )
        )
        return {guid: (number, count) for guid, number, count in rows if count > 1}

    async def create_or_update(
        self,
        user_guid: uuid.UUID,
        media_item_guid: uuid.UUID,
        progress_seconds: float,
        duration_seconds: float | None = None,
        progress_percentage: float | None = None,
        extra_data: str | None | Callable[[ViewingHistory | None], str] = None,
        event: PlaybackEvent = PlaybackEvent(),
        telemetry: PlaybackSample | None = None,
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

        existing = await writable_history(
            self.db,
            user_guid,
            media_item_guid,
            event,
            progress_seconds,
            duration_seconds,
            progress_percentage,
        )
        if existing and (
            existing.is_current is False
            or (event.kind == "game" and load_extra_data(existing).get("game_session"))
        ):
            # A late event or a game rejoin must not reset progress or recency.
            await self.db.commit()
            return existing
        history = existing or ViewingHistory(
            user_guid=user_guid,
            media_item_guid=media_item_guid,
            playback_id=event.playback_id,
        )
        # Multiple plays can finish within one database clock tick.
        history.last_watched_at = datetime.now(UTC)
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
        _apply_progress(history, progress_percentage, is_new=history.guid is None)
        if history.guid is None:
            self.db.add(history)
        if telemetry is not None:
            await self.db.flush()
            await record_activity(
                self.db,
                history,
                telemetry,
                now=history.last_watched_at,
                position=int(history.progress_seconds),
                event=event.kind,
            )
        await self.db.commit()
        await self.db.refresh(history)
        if history.is_completed and not was_completed:
            await _enqueue_rec_rebuilds_for_watcher_and_friends(self.db, user_guid)
        return history

    async def start_game(
        self, user_guid: uuid.UUID, media_item_guid: uuid.UUID, reference: str
    ):
        """Each launch owns its duration. Rejoining a parked game keeps it intact."""
        await self.create_or_update(
            user_guid=user_guid,
            media_item_guid=media_item_guid,
            progress_seconds=0,
            progress_percentage=0,
            event=PlaybackEvent(playback_key(reference), "game"),
            extra_data=lambda row: json.dumps(
                {**load_extra_data(row), "game_session": reference}
            ),
        )

    async def save_game_time(
        self,
        user_guid: uuid.UUID,
        media_item_guid: uuid.UUID,
        reference: str,
        elapsed: int,
        *,
        telemetry: PlaybackSample | None = None,
        event: str = "progress",
    ) -> None:
        """A delayed heartbeat must not overwrite a newer launch or undo deletion."""
        row = await self.get_history_entry(user_guid, media_item_guid, lock=True)
        if row and load_extra_data(row).get("game_session", reference) == reference:
            row.progress_seconds = max(row.progress_seconds, elapsed)
            if telemetry is not None:
                await record_activity(
                    self.db,
                    row,
                    telemetry,
                    now=datetime.now(UTC),
                    position=elapsed,
                    event=event,
                )
        await self.db.commit()

    async def update_playback_preferences(
        self,
        *,
        user_guid: uuid.UUID,
        media_item_guid: uuid.UUID,
        preference_updates: dict[str, object | None],
    ) -> ViewingHistory:
        """Persist per-item playback preferences on the user's history row.

        ``preference_updates`` maps a preference key to its new value; a value
        of ``None`` removes that key. Only the keys present in the mapping are
        touched. Creates the history row if it does not exist yet. Commits.
        """
        await lock_history(self.db, user_guid, media_item_guid)
        history = await self.get_history_entry(user_guid, media_item_guid, lock=True)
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

        extra_data = load_extra_data(history)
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

    @staticmethod
    def _continue_candidates(
        user: User, permissions: EffectivePermissions, content_type: str | None
    ):
        """Rank before limiting. Keep real resume positions, even in the first 5%."""
        parent = aliased(MediaItem)
        history = ViewingHistory
        episode = MediaItem.media_type.in_((MediaType.SHOWS, MediaType.EPISODES))
        song = MediaItem.media_type == MediaType.SONGS
        # Typed episodes may belong directly to a show. A legacy SHOWS child
        # at that depth is a season, not a playable episode.
        context_guid = case(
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
        rank = func.row_number().over(
            partition_by=func.coalesce(context_guid, MediaItem.guid),
            order_by=(
                history.is_completed,
                history.last_watched_at.desc(),
                history.guid.desc(),
            ),
        )
        query = (
            select(
                history.guid.label("entry"),
                context_guid.label("context_guid"),
                rank.label("priority"),
            )
            .join(history.media_item)
            .outerjoin(parent, MediaItem.parent_guid == parent.guid)
            .where(history.user_guid == user.guid, history.is_current.is_(True))
        )
        kind, type_filter = _history_filter(content_type)
        if type_filter is not None:
            query = query.where(type_filter)
        candidates = _in_progress()
        if kind in {None, "episode", "music"}:
            # Do not expose a restricted parent through a visible track or episode.
            visible = visible_items(select(MediaItem.guid), user, permissions)
            query = query.where(
                or_(
                    ~(episode | song),
                    and_(song, MediaItem.parent_guid.is_(None)),
                    and_(
                        parent.guid.in_(visible),
                        or_(
                            parent.parent_guid.is_(None),
                            parent.parent_guid.in_(visible),
                        ),
                    ),
                )
            )
        if kind in {None, "episode"}:
            candidates = or_(
                candidates,
                and_(
                    episode,
                    context_guid.isnot(None),
                    history.is_completed.is_(True),
                ),
            )
        ranked = visible_items(query.where(candidates), user, permissions).subquery()
        return (
            select(history, ranked.c.context_guid)
            .join(ranked, ranked.c.entry == history.guid)
            .where(ranked.c.priority == 1)
            .order_by(history.last_watched_at.desc(), history.guid.desc())
        )

    async def get_continue_watching(
        self,
        user: User,
        permissions: EffectivePermissions,
        content_type: str | None = None,
        limit: int = 10,
        *,
        available_only: bool = False,
    ) -> list[Continuation]:
        """Load artwork and file details only for the selected playback targets."""
        selected = await self.continue_targets(
            user, permissions, content_type, limit, available_only=available_only
        )
        if not selected:
            return []
        media = await self.db.scalars(
            select(MediaItem)
            .where(MediaItem.guid.in_([item.guid for item in selected]))
            .options(
                *MEDIA_ITEM_LOAD_OPTIONS,
                selectinload(MediaItem.parent).selectinload(MediaItem.parent),
            )
        )
        by_id = {item.guid: item for item in media}
        return [
            Continuation(by_id[guid], watched_at, history, context_guid)
            for guid, watched_at, history, context_guid in selected
            if guid in by_id
        ]

    async def continue_targets(
        self,
        user: User,
        permissions: EffectivePermissions,
        content_type: str | None = None,
        limit: int = 10,
        *,
        available_only: bool = True,
        catalog_filter: ColumnElement[bool] | None = None,
    ) -> list[ContinueTarget]:
        """Resolve the same next episode or music context for layouts and the live row."""
        query = self._continue_candidates(user, permissions, content_type)
        selected: list[ContinueTarget] = []
        offset = 0
        batch_size = max(20, limit)
        while len(selected) < limit:
            rows = (await self.db.execute(query.offset(offset).limit(batch_size))).all()
            finished = [show_id for entry, show_id in rows if entry.is_completed]
            choices = await self._episode_choices(user, permissions, finished)
            candidates = []
            for entry, context_guid in rows:
                if entry.is_completed:
                    choice = choices.get(context_guid)
                    if choice is None or choice.action != "next":
                        continue  # Do not replay a finale or start an unrelated show.
                    candidates.append(
                        ContinueTarget(
                            choice.guid, entry.last_watched_at, None, context_guid
                        )
                    )
                else:
                    candidates.append(
                        ContinueTarget(
                            entry.media_item_guid,
                            entry.last_watched_at,
                            entry,
                            context_guid,
                        )
                    )
            if available_only and candidates:
                from streamarr.modules.libraries.services.catalog_availability import (
                    browse_sources,
                    catalog_condition,
                )
                from streamarr.modules.media.services.media_access import (
                    catalog_limit,
                )

                # Resolve the actual next episode first. Continue cards point at
                # playable leaves, so sibling files must not qualify this target.
                if catalog_filter is None:
                    sources = await browse_sources(
                        self.db, catalog_limit(user, permissions), include_parents=False
                    )
                    catalog_filter = await catalog_condition(
                        self.db, user, permissions, sources=sources
                    )
                eligible = set(
                    await self.db.scalars(
                        select(MediaItem.guid).where(
                            MediaItem.guid.in_([row.guid for row in candidates]),
                            catalog_filter,
                        )
                    )
                )
                candidates = [row for row in candidates if row.guid in eligible]
            selected.extend(candidates[: limit - len(selected)])
            if len(rows) < batch_size:
                break
            offset += len(rows)
        return selected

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
        """Aggregate plays and current positions in the same database snapshot."""
        history = ViewingHistory
        done = history.is_completed.is_(True)
        result = await self.db.execute(
            select(
                func.count(),
                func.count().filter(done, MediaItem.media_type == MediaType.MOVIES),
                func.count().filter(done, episode_clause()),
                func.coalesce(func.sum(history.progress_seconds), 0),
                func.count().filter(done),
                func.count().filter(
                    history.is_current.is_(True), ~done, history.progress_seconds > 0
                ),
            )
            .select_from(history)
            .join(history.media_item)
            .where(history.user_guid == user_guid)
        )
        total, movies, episodes, seconds, completed, in_progress = result.one()
        return {
            "total_watched": total,
            "total_movies_watched": movies,
            "total_episodes_watched": episodes,
            "total_watch_time_seconds": seconds,
            "total_watch_time_hours": round(seconds / 3600, 2),
            "completed_content": completed,
            "in_progress_content": in_progress,
        }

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
        choices = await self._episode_choices(
            user, permissions, [show.guid for show in shows]
        )
        if not include_unwatched:
            choices = {
                guid: choice
                for guid, choice in choices.items()
                if choice.action != "start"
            }
        if not choices:
            return []
        episodes = await self.db.scalars(
            select(MediaItem).where(
                MediaItem.guid.in_([choice.guid for choice in choices.values()])
            )
        )
        by_id = {episode.guid: episode for episode in episodes}
        result = []
        for show in shows:
            if show.guid in choices:
                target, number, action, seconds = choices[show.guid]
                if target in by_id:
                    result.append((show, by_id[target], number, action, seconds))
        return result

    async def _episode_choices(
        self, user: User, permissions: EffectivePermissions, show_guids: list[uuid.UUID]
    ) -> dict[uuid.UUID, _EpisodeChoice]:
        """Share one user-scoped, season-aware selection across Next Up and Continue."""
        if not show_guids:
            return {}
        season = aliased(MediaItem)
        query = (
            select(
                func.coalesce(season.parent_guid, season.guid).label("show_guid"),
                season.parent_guid.label("season_parent"),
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
                    ViewingHistory.is_current.is_(True),
                    ViewingHistory.media_item_guid == MediaItem.guid,
                ),
            )
            .where(
                or_(
                    season.parent_guid.in_(show_guids),
                    and_(
                        season.guid.in_(show_guids),
                        season.parent_guid.is_(None),
                        MediaItem.media_type == MediaType.EPISODES,
                    ),
                ),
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
            numbers[row.episode_guid] = (
                season_number(row) if row.season_parent else None
            )
        choices = {}
        for show_guid, entries in grouped.items():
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
            choices[show_guid] = _EpisodeChoice(
                target, numbers[target], action, seconds
            )
        return choices

    async def get_history_entry(
        self, user_guid: uuid.UUID, media_item_guid: uuid.UUID, *, lock: bool = False
    ) -> ViewingHistory | None:
        """The user's history row for a single item, or ``None``."""
        query = select(ViewingHistory).where(
            ViewingHistory.user_guid == user_guid,
            ViewingHistory.media_item_guid == media_item_guid,
            ViewingHistory.is_current.is_(True),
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
            .where(
                ViewingHistory.user_guid == user_guid,
                ViewingHistory.is_current.is_(True),
            )
            .options(
                joinedload(ViewingHistory.media_item).load_only(
                    MediaItem.title, MediaItem.media_type
                )
            )
            .order_by(ViewingHistory.updated_at.desc())
            .limit(limit)
        )
        return list(result.scalars().all())
