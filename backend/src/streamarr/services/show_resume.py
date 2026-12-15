"""Show resume episode selection."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.models.media import MediaItem, MediaType
from streamarr.models.viewing_history import ViewingHistory
from streamarr.services.library import MEDIA_ITEM_LOAD_OPTIONS


class ShowResumeError(Exception):
    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


@dataclass(slots=True)
class ShowResumeResult:
    episode: MediaItem
    action: str
    season_number: int
    episode_number: int
    progress_seconds: float


class ShowResumeService:
    def __init__(self, db) -> None:
        self.db = db

    async def get_show(self, show_guid: UUID) -> MediaItem | None:
        result = await self.db.execute(
            select(MediaItem).where(
                MediaItem.guid == show_guid,
                MediaItem.media_type == MediaType.SHOWS,
                MediaItem.parent_guid.is_(None),
            )
        )
        return result.scalars().first()

    async def get_resume_episode(
        self,
        show_guid: UUID,
        *,
        user_guid: UUID,
        load_details: bool = True,
    ) -> ShowResumeResult:
        seasons = dict(
            (
                await self.db.execute(
                    select(MediaItem.guid, MediaItem.sequence_number).filter_by(
                        parent_guid=show_guid
                    )
                )
            ).all()
        )
        if not seasons:
            raise ShowResumeError("No seasons found for this show")
        episodes = list(
            await self.db.scalars(
                select(MediaItem).where(MediaItem.parent_guid.in_(seasons))
            )
        )
        episodes.sort(
            key=lambda ep: (
                seasons[ep.parent_guid] or 0,
                ep.sequence_number or 0,
                ep.guid,
            )
        )
        target, action, progress = await find_next_episode(self.db, episodes, user_guid)
        if target is None:
            raise ShowResumeError("No episodes found for this show")
        if load_details:
            # Load files, releases and external IDs for the returned episode only.
            target = (
                await self.db.scalars(
                    select(MediaItem)
                    .filter_by(guid=target.guid)
                    .options(*MEDIA_ITEM_LOAD_OPTIONS)
                )
            ).one()
        return ShowResumeResult(
            target,
            action,
            seasons[target.parent_guid] or 0,
            target.sequence_number or 0,
            progress,
        )


def is_episode_candidate(item: MediaItem) -> bool:
    """Legacy SHOWS children still need a season parent check before prefetch."""
    return item.media_type == MediaType.EPISODES or (
        item.media_type == MediaType.SHOWS and item.parent_guid is not None
    )


async def find_next_episode(
    db: AsyncSession,
    episodes: list[MediaItem],
    user_guid: UUID,
) -> tuple[MediaItem | None, str | None, int]:
    """Find the next episode to play based on viewing history.

    Returns (target_episode, action, progress_seconds).
    Actions: "resume", "next", "start", "replay"
    """

    if not episodes:
        return None, None, 0

    episode_guids = [ep.guid for ep in episodes]
    ep_index = {ep.guid: i for i, ep in enumerate(episodes)}

    # Get viewing history ordered by most recently watched
    history_result = await db.execute(
        select(ViewingHistory)
        .where(
            ViewingHistory.user_guid == user_guid,
            ViewingHistory.media_item_guid.in_(episode_guids),
        )
        .order_by(ViewingHistory.last_watched_at.desc())
    )
    history_items = history_result.scalars().all()

    # 1. In-progress episode (>5% watched, not completed)
    for h in history_items:
        if not h.is_completed and h.progress_percentage > 5:
            idx = ep_index.get(h.media_item_guid)
            if idx is not None:
                return episodes[idx], "resume", h.progress_seconds

    # 2. Last completed episode → next in sequence
    for h in history_items:
        if h.is_completed:
            idx = ep_index.get(h.media_item_guid)
            if idx is not None:
                next_idx = idx + 1
                if next_idx < len(episodes):
                    return episodes[next_idx], "next", 0
                else:
                    # All watched — replay from first
                    return episodes[0], "replay", 0

    # 3. No history — start from first
    return episodes[0], "start", 0
