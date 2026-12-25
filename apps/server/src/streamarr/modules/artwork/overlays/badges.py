"""Viewer-specific poster details. Never bake playback history into shared artwork."""

from sqlalchemy import func, select, union_all
from sqlalchemy.orm import aliased

from streamarr.modules.artwork.overlays.context import resolution_label
from streamarr.modules.media.models.media import (
    AvailabilityStatus,
    MediaFile,
    MediaItem,
    MediaType,
)
from streamarr.modules.media.services.media_access import (
    can_read_media,
    max_age_for_user,
)
from streamarr.modules.playback.models.viewing_history import ViewingHistory
from streamarr.modules.playback.services.decision import parse_probe_data
from streamarr.shared.age_rating import age_filter_clause


def _members(roots, max_age):
    # A show may have direct episodes or episodes grouped into seasons.
    parent = aliased(MediaItem)
    direct = select(MediaItem.parent_guid, MediaItem.guid).where(
        MediaItem.parent_guid.in_(roots)
    )
    nested = (
        select(parent.parent_guid, MediaItem.guid)
        .join(parent, parent.guid == MediaItem.parent_guid)
        .where(parent.parent_guid.in_(roots))
    )
    if max_age is not None:
        allowed = age_filter_clause(max_age)
        direct = direct.where(allowed)
        nested = nested.where(allowed, age_filter_clause(max_age, model=parent))
    return union_all(
        select(MediaItem.guid.label("root"), MediaItem.guid.label("member")).where(
            MediaItem.guid.in_(roots)
        ),
        direct,
        nested,
    ).cte("poster_members")


async def poster_badges(db, user, permissions, guids):
    from streamarr.modules.playback.services.session import _is_hdr_video

    rows = await db.execute(
        select(
            MediaItem.guid,
            MediaItem.media_type,
            MediaItem.content_rating,
            MediaItem.min_age,
            MediaItem.inherited_min_age,
            MediaItem.availability_status,
        ).where(MediaItem.guid.in_(guids))
    )
    result = {}
    for item in rows:
        if can_read_media(user, permissions, item):
            result[item.guid] = {
                "content_rating": item.content_rating,
                "min_age": item.min_age,
                "local": item.media_type == MediaType.GAMES
                and item.availability_status == AvailabilityStatus.AVAILABLE,
            }
    if not result:
        return {}
    members = _members(list(result), max_age_for_user(user))
    # Rank by height before fetching probes so a long show needs only one JSON blob.
    files = (
        select(
            members.c.root,
            MediaFile.guid,
            func.row_number()
            .over(
                partition_by=members.c.root,
                order_by=(MediaFile.height.desc().nulls_last(), MediaFile.guid),
            )
            .label("rank"),
        )
        .join(MediaFile, MediaFile.media_item_guid == members.c.member)
        .subquery()
    )
    best = await db.execute(
        select(files.c.root, MediaFile.height, MediaFile.probe_data)
        .join(MediaFile, MediaFile.guid == files.c.guid)
        .where(files.c.rank == 1)
    )
    for root, height, raw in best:
        probe = parse_probe_data(raw)
        try:
            hdr = _is_hdr_video(probe) or str(
                (probe or {}).get("hdr_format")
            ).upper() in {
                "HDR10",
                "HDR10+",
                "HLG",
                "DV",
                "DOLBY VISION",
            }
        except (AttributeError, TypeError, KeyError, IndexError):
            hdr = False
        result[root].update(local=True, resolution=resolution_label(height), hdr=hdr)
    history = (
        select(
            members.c.root,
            ViewingHistory.progress_percentage,
            ViewingHistory.is_completed,
            func.row_number()
            .over(
                partition_by=members.c.root,
                order_by=(ViewingHistory.last_watched_at.desc(), ViewingHistory.guid),
            )
            .label("rank"),
        )
        .join(ViewingHistory, ViewingHistory.media_item_guid == members.c.member)
        .where(ViewingHistory.is_current.is_(True))
        .where(ViewingHistory.user_guid == user.guid)
        .subquery()
    )
    for row in await db.execute(select(history).where(history.c.rank == 1)):
        if not row.is_completed and 0 < row.progress_percentage < 100:
            result[row.root]["progress"] = row.progress_percentage
    return result
