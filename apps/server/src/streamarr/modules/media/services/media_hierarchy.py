"""Shared rules for the show -> season -> episode hierarchy.

The show plugin types the three levels ``SHOWS -> SEASONS -> EPISODES``, but
rows written by older importers (and by some library imports) are typed
``SHOWS`` all the way down. A bare ``media_type == MediaType.SHOWS`` test
therefore matches the top level and nothing else, which is how a scanned
episode ended up with no show title in the player while the very same episode
resolved fine in the continue-watching row: that code keyed off
``parent_guid`` instead.

Both shapes have to resolve, so the rule lives here once instead of being
open-coded per call site. ``MediaType`` is generated from the registered
plugins, which is why its members are read with ``getattr`` - an unloaded
plugin means the member does not exist at all.
"""

from __future__ import annotations

import re
from typing import Any

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from streamarr.modules.media.models.media import MediaItem, MediaType

SHOW = "show"
SEASON = "season"
EPISODE = "episode"


def episode_type() -> Any | None:
    """The media type the show plugin uses for an episode, if registered."""
    return getattr(MediaType, "EPISODES", None)


def season_type() -> Any | None:
    """The media type the show plugin uses for a season, if registered."""
    return getattr(MediaType, "SEASONS", None)


def show_tree_types() -> frozenset[Any]:
    """Every media type that belongs to the show tree."""
    return frozenset(
        media_type
        for name in ("SHOWS", "SEASONS", "EPISODES")
        if (media_type := getattr(MediaType, name, None)) is not None
    )


def is_show_tree(media_type: Any) -> bool:
    """Whether ``media_type`` is a show, a season or an episode."""
    return media_type in show_tree_types()


def episode_clause():
    """SQL counterpart to show_level for typed and older nested episodes."""
    return or_(
        MediaItem.media_type == MediaType.EPISODES,
        and_(
            MediaItem.media_type == MediaType.SHOWS,
            MediaItem.parent.has(MediaItem.parent_guid.isnot(None)),
        ),
    )


def is_episode_candidate(item: MediaItem) -> bool:
    """Quick filter before loading the parent to resolve a legacy SHOWS row."""
    return item.media_type == episode_type() or (
        item.media_type == MediaType.SHOWS and item.parent_guid is not None
    )


def show_level(media_item: MediaItem, parent: MediaItem | None) -> str:
    """Level of ``media_item`` in the show tree: show, season or episode.

    ``parent`` is the item's own parent row - ``None`` when it is missing or
    was not loaded. The explicit episode type wins, so an episode hanging
    directly off a show is still an episode; for the legacy SHOWS-only shape
    the depth of the chain decides.
    """
    if not media_item.parent_guid:
        return SHOW
    if media_item.media_type == episode_type():
        return EPISODE
    if parent is not None and parent.parent_guid:
        return EPISODE
    return SEASON


async def show_parents(
    db: AsyncSession, item: MediaItem, *, with_external_ids: bool = False
) -> tuple[MediaItem | None, MediaItem | None]:
    """Resolve at most two ancestors. Never follow a cycle or cross into another library type."""
    if not is_show_tree(item.media_type) or not item.parent_guid:
        return None, None
    parent = await db.get(MediaItem, item.parent_guid)
    if (
        parent is None
        or parent.guid == item.guid
        or not is_show_tree(parent.media_type)
    ):
        return None, None
    if parent.parent_guid in (item.guid, parent.guid):
        return None, None
    root_id = parent.parent_guid or parent.guid
    if with_external_ids:
        result = await db.execute(
            select(MediaItem)
            .where(MediaItem.guid == root_id)
            .options(joinedload(MediaItem.external_ids))
        )
        show = result.unique().scalar_one_or_none()
    else:
        show = await db.get(MediaItem, root_id) if parent.parent_guid else parent
    if not show or show.parent_guid or show.media_type != MediaType.SHOWS:
        return None, None
    return (parent, show) if parent.parent_guid else (show, None)


def season_number(season: MediaItem) -> int | None:
    if season.sequence_number is not None:
        return season.sequence_number
    match = re.search(r"(?i)\b(?:season\s+|staffel\s+|s)(\d+)\b", season.title or "")
    return int(match[1]) if match else None


def empty_hierarchy() -> dict[str, Any]:
    return {
        "show_title": None,
        "show_guid": None,
        "season_number": None,
        "episode_number": None,
    }


def hierarchy_labels(
    media_item: MediaItem,
    parent: MediaItem | None,
    grandparent: MediaItem | None,
) -> dict[str, Any]:
    """Season/episode numbers and the owning show for a show-tree item.

    Returns the four keys the detail payload and the viewing-history payloads
    carry. A season reports its own number and no episode number, a show
    reports neither. ``grandparent`` is only consulted for an episode, where
    it is the show; for a season the parent already is the show.
    """
    labels = empty_hierarchy()
    level = show_level(media_item, parent)
    if level == SHOW:
        return labels

    if level == EPISODE:
        labels["episode_number"] = media_item.sequence_number
        # An episode may hang directly off the show, without a season row.
        show = parent
        if parent is not None and (
            parent.parent_guid or parent.media_type == season_type()
        ):
            labels["season_number"] = season_number(parent)
            show = grandparent
    else:
        labels["season_number"] = season_number(media_item)
        show = parent

    if show is not None:
        labels["show_title"] = show.title
        labels["show_guid"] = show.guid
    return labels
