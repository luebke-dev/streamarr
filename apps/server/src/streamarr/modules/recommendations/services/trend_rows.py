"""Use one hero ranking across libraries, without changing saved provider lists."""

from collections import Counter
from datetime import UTC, datetime, timedelta
from itertools import zip_longest
from uuid import UUID

from sqlalchemy import ColumnElement, case, func, or_, select, true, union_all
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from streamarr.modules.collections.models.list import (
    List,
    ListItem,
    ListType,
    ListVisibility,
)
from streamarr.modules.collections.services.list import (
    MEDIA_TYPE_TO_ITEM_TYPE,
    ListService,
)
from streamarr.modules.gaming.services.game_editions import GameEditions
from streamarr.modules.libraries.services.catalog_availability import media_ids
from streamarr.modules.libraries.types.categories import category_for
from streamarr.modules.media.models.media import MediaItem, MediaType
from streamarr.modules.media.services.media_access import catalog_limit
from streamarr.modules.playback.models.viewing_history import (
    PlaybackSpan,
    ViewingHistory,
)
from streamarr.modules.playback.services.playthroughs import play_context_guid
from streamarr.modules.recommendations.services.trending import TrendingService
from streamarr.shared.age_rating import age_filter_clause

CHARTS = TrendingService.chart_sources()
# The first type is the library's display unit. Starts of its children
# contribute to that title instead of taking up individual carousel slots.
START_TYPES = {
    "MOVIES": (MediaType.MOVIES,),
    "SHOWS": (MediaType.SHOWS, MediaType.EPISODES),
    "GAMES": (MediaType.GAMES,),
    "MUSIC": (MediaType.ALBUMS, MediaType.SONGS),
    "BOOKS": (MediaType.BOOKS, MediaType.AUDIOBOOK_CHAPTERS),
}
WINDOW = timedelta(days=14)


def _provider_ranks(categories: tuple[str, ...], allowed: ColumnElement[bool]):
    return (
        select(List.update_source, MediaItem.media_type, ListItem.item_guid)
        .join_from(List, ListItem, ListItem.list_guid == List.guid)
        .join(MediaItem, MediaItem.guid == ListItem.item_guid)
        .where(
            List.update_source.in_(
                [key for key, kind in CHARTS.items() if kind.value in categories]
            ),
            List.owner_guid.is_(None),
            List.list_type == ListType.SYSTEM,
            List.visibility == ListVisibility.PUBLIC,
            List.is_active,
            List.deleted_at.is_(None),
            allowed,
        )
        .order_by(
            List.update_source, ListItem.order_index.asc().nulls_last(), ListItem.guid
        )
    )


def _recent_starts(categories: tuple[str, ...], allowed: ColumnElement[bool]):
    """One row per title. A manual completion or a player heartbeat is not a new start."""
    h = ViewingHistory
    parent = aliased(MediaItem)
    target = case(
        (MediaItem.media_type == MediaType.AUDIOBOOK_CHAPTERS, MediaItem.parent_guid),
        else_=func.coalesce(play_context_guid(parent), MediaItem.guid),
    )
    now = datetime.now(UTC)
    # A recorded span also covers clients which did not supply a playback ID.
    measured = (
        select(PlaybackSpan.guid)
        .where(
            PlaybackSpan.history_guid == h.guid,
            PlaybackSpan.ended_at > PlaybackSpan.started_at,
        )
        .exists()
    )
    visible = select(MediaItem.guid).where(allowed).correlate(None)
    return (
        select(target, func.count(), func.max(h.first_watched_at))
        .select_from(h)
        .join(h.media_item)
        .outerjoin(parent, parent.guid == MediaItem.parent_guid)
        .where(
            h.last_watched_at >= now - WINDOW,
            h.first_watched_at.between(now - WINDOW, now),
            or_(h.playback_id.is_not(None), measured),
            MediaItem.media_type.in_(
                [kind for key in categories for kind in START_TYPES[key]]
            ),
            allowed,
            or_(parent.guid.is_(None), parent.guid.in_(visible)),
            or_(parent.parent_guid.is_(None), parent.parent_guid.in_(visible)),
        )
        .group_by(target)
    )


async def _ranked_ids(
    db: AsyncSession,
    categories: tuple[str, ...],
    editions: GameEditions,
    allowed: ColumnElement[bool],
) -> list[UUID]:
    external = []
    if any(kind.value in categories for kind in CHARTS.values()):
        rows = await db.execute(_provider_ranks(categories, allowed))
        external = [guid for source, kind, guid in rows if CHARTS[source] == kind]
    # Consolidate editions before comparing popularity. No identity, time or
    # play count is exposed in the returned cards or in a public system list.
    counts: Counter[UUID] = Counter()
    latest: dict[UUID, datetime] = {}
    for guid, count, started in await db.execute(_recent_starts(categories, allowed)):
        key = editions.preferred(guid)
        counts[key] += count
        latest[key] = max(started, latest.get(key, started))
    ranked = sorted(counts, key=lambda g: (-counts[g], -latest[g].timestamp(), g))
    return editions.ranked([*external, *ranked])


async def _fill_recent(
    db: AsyncSession,
    groups: dict[str, list[UUID]],
    by_id: dict[UUID, MediaType],
    visible: ColumnElement[bool],
    allowed: ColumnElement[bool],
    limit: int,
) -> None:
    """Bound each library independently. New releases never push out its chart or starts."""
    queries = []
    for key, group in groups.items():
        remaining = limit - len(group)
        if remaining <= 0:
            continue
        kind = START_TYPES[key][0]
        kinds = START_TYPES[key] if key == "MUSIC" else (kind,)
        recent = select(
            MediaItem.guid, MediaItem.media_type, MediaItem.created_at
        ).where(MediaItem.media_type.in_(kinds), visible)
        if kind in (MediaType.MOVIES, MediaType.SHOWS, MediaType.GAMES):
            recent = recent.where(MediaItem.parent_guid.is_(None))
        else:
            # Keep albums and books of excluded artists or authors out of the fallback.
            parent_ids = select(MediaItem.guid).where(allowed).correlate(None)
            if key == "MUSIC":
                # A song can have both an album and an artist. An excluded
                # ancestor cannot reappear through a track in the last slots.
                parent_ids = parent_ids.where(
                    or_(
                        MediaItem.parent_guid.is_(None),
                        MediaItem.parent_guid.in_(parent_ids),
                    )
                )
                recent = recent.order_by(MediaItem.media_type == MediaType.SONGS)
            recent = recent.where(
                or_(
                    MediaItem.parent_guid.is_(None),
                    MediaItem.parent_guid.in_(parent_ids),
                )
            )
        if group:
            recent = recent.where(~media_ids(db, set(group)))
        recent = recent.order_by(
            MediaItem.created_at.desc().nulls_last(), MediaItem.guid
        )
        queries.append(select(recent.limit(remaining).subquery()))
    if queries:
        latest = union_all(*queries).subquery()
        ordered = select(latest.c.guid, latest.c.media_type).order_by(
            latest.c.media_type == MediaType.SONGS,
            latest.c.created_at.desc().nulls_last(),
            latest.c.guid,
        )
        for guid, kind in await db.execute(ordered):
            by_id[guid] = kind
            category = category_for(kind)
            if category in groups:
                groups[category].append(guid)


async def trend_cards(
    db: AsyncSession,
    media_type: str | None,
    current_user,
    catalog_filter: ColumnElement[bool] | None = None,
    *,
    editions: GameEditions | None = None,
    limit: int = 20,
    permissions=None,
) -> list[dict]:
    """Apply viewer-specific filters to the preferred targets before allocating slots."""
    categories = tuple(
        key for key in START_TYPES if not media_type or key == media_type.upper()
    )
    if not categories or limit < 1:
        return []
    allowed = age_filter_clause(
        catalog_limit(current_user, permissions)
    ) & MediaItem.guid.not_in(ListService.excluded_media(current_user.guid))
    ranked = await _ranked_ids(db, categories, editions or GameEditions(), allowed)
    visible = allowed & (catalog_filter if catalog_filter is not None else true())
    groups: dict[str, list[UUID]] = {key: [] for key in categories}
    by_id: dict[UUID, MediaType] = {}
    if ranked:
        eligible = select(MediaItem.guid, MediaItem.media_type).where(
            media_ids(db, set(ranked)), visible
        )
        by_id.update((await db.execute(eligible)).tuples().all())
        for guid in ranked:
            if guid in by_id and (key := category_for(by_id[guid])) and key in groups:
                groups[key].append(guid)
    await _fill_recent(db, groups, by_id, visible, allowed, limit)
    # Interleave rather than concatenating. A library with fewer items frees
    # its unused places for other libraries, retaining each library's ranking.
    rounds = zip_longest(*(group[:limit] for group in groups.values()))
    ordered = [g for row in rounds for g in row if g is not None][:limit]
    cards = await ListService(db, viewer=current_user).get_card_data(
        ordered, getattr(current_user, "ui_language", None)
    )
    return [
        {**cards[g], "type": MEDIA_TYPE_TO_ITEM_TYPE[by_id[g].value]}
        for g in ordered
        if g in cards
    ]
