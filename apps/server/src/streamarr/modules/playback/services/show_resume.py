"""Show resume episode selection."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.libraries.services.library import MEDIA_ITEM_LOAD_OPTIONS
from streamarr.modules.media.models.media import MediaItem, MediaType
from streamarr.modules.playback.models.viewing_history import ViewingHistory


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
        visible: Callable[[MediaItem], bool] | None = None,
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
        if visible:
            episodes = [item for item in episodes if visible(item)]
        episodes.sort(
            key=lambda ep: (
                seasons[ep.parent_guid] or 0,
                ep.sequence_number or 0,
                ep.guid,
            )
        )
        target, action, progress = await find_next_episode(self.db, episodes, user_guid)
        if target is None or action is None:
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

    by_guid = {ep.guid: ep for ep in episodes}
    history_result = await db.execute(
        select(ViewingHistory)
        .where(
            ViewingHistory.is_current.is_(True),
            ViewingHistory.user_guid == user_guid,
            ViewingHistory.media_item_guid.in_(by_guid),
        )
        .order_by(ViewingHistory.last_watched_at.desc())
    )
    guid, action, progress = select_next_episode(
        list(by_guid), history_result.scalars()
    )
    return by_guid[guid], action, progress


def select_next_episode(
    episode_guids: list[UUID], newest_first, *, furthest_completed=False
):
    """Choose from a nonempty ordered episode list and the viewer's history.

    Next Up follows the furthest completed episode even after a rewatch.
    Direct playback follows the most recently completed episode instead.
    """
    positions = {guid: index for index, guid in enumerate(episode_guids)}
    completed = None
    for history in newest_first:
        index = positions.get(history.media_item_guid)
        if index is None:
            continue
        if not history.is_completed and history.progress_percentage > 5:
            return episode_guids[index], "resume", history.progress_seconds
        if history.is_completed and (
            completed is None or (furthest_completed and index > completed)
        ):
            completed = index
    if completed is None:
        return episode_guids[0], "start", 0
    if completed + 1 == len(episode_guids):
        return episode_guids[0], "replay", 0
    return episode_guids[completed + 1], "next", 0
