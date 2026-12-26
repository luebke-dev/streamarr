"""Viewer-specific poster details. Never bake playback history into shared artwork."""

from sqlalchemy import case, func, select, union_all
from sqlalchemy.orm import aliased, joinedload, load_only

from streamarr.modules.acquisition.parsers.release_parser import ReleaseParser
from streamarr.modules.acquisition.services.acquisition import policy
from streamarr.modules.acquisition.services.auto_download import AutoDownloadService
from streamarr.modules.artwork.overlays.context import resolution_label
from streamarr.modules.gaming.services.container_profiles import configured_game_start
from streamarr.modules.libraries.services.catalog_availability import download_sources
from streamarr.modules.libraries.types.categories import category_for
from streamarr.modules.media.models.media import (
    MediaFile,
    MediaItem,
    MediaType,
)
from streamarr.modules.media.services.media_access import (
    can_read_media,
    visible_items,
)
from streamarr.modules.playback.models.viewing_history import ViewingHistory
from streamarr.modules.playback.services.decision import parse_probe_data


def _members(roots, user, permissions):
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
    return union_all(
        select(MediaItem.guid.label("root"), MediaItem.guid.label("member")).where(
            MediaItem.guid.in_(roots)
        ),
        visible_items(direct, user, permissions),
        visible_items(
            visible_items(nested, user, permissions), user, permissions, model=parent
        ),
    ).cte("poster_members")


def _offer_quality(item, release) -> tuple[int, bool]:
    if category_for(item.media_type) not in {"MOVIES", "SHOWS"}:
        return 0, False
    metadata = release.release_metadata or {}
    hdr = isinstance(metadata, dict) and (
        metadata.get("is_hdr") is True or metadata.get("is_dolby_vision") is True
    )
    return ReleaseParser.release_height(release) or 0, hdr or ReleaseParser.has_hdr(
        release.title
    )


async def _add_downloads(db, user, members, result):
    missing = [key for key, badge in result.items() if not badge["local"]]
    if not missing:
        return
    transports, enabled = await download_sources(db)
    if not enabled:
        return
    kinds = [kind for kind in MediaType if category_for(kind) in enabled]
    query = (
        select(members.c.root, MediaItem)
        .join(MediaItem, MediaItem.guid == members.c.member)
        .where(
            members.c.root.in_(missing),
            MediaItem.media_type.in_(kinds),
            MediaItem.releases.any(),
        )
    )
    fields = [MediaItem.media_type, MediaItem.monitored, MediaItem.monitored_source]
    if (await policy(db)).assignments:
        # Assignment rules inspect the series, even for an individual episode.
        source = (
            MediaItem.parent_guid,
            MediaItem.media_type,
            MediaItem.title,
            MediaItem.original_title,
            MediaItem.extra_data,
        )
        fields.extend(source)
        query = query.options(
            joinedload(MediaItem.parent)
            .load_only(*source)
            .joinedload(MediaItem.parent)
            .load_only(*source)
        )
    pairs = (await db.execute(query.options(load_only(*fields)))).all()
    choices = await AutoDownloadService(db).preferred_offers(
        {item.guid: item for _, item in pairs}, str(user.guid), transports
    )
    # Rank releases per episode first. Only then compare the selected versions
    # within a series, keeping resolution and HDR together on the same release.
    best = {}
    for root, item in pairs:
        if release := choices.get(item.guid):
            quality = _offer_quality(item, release)
            if root not in best or quality > best[root]:
                best[root] = quality
    for root, (height, hdr) in best.items():
        result[root].update(
            downloadable=True, resolution=resolution_label(height), hdr=hdr
        )


async def poster_badges(db, user, permissions, guids):
    from streamarr.modules.playback.services.session import _is_hdr_video

    rows = await db.execute(
        select(
            MediaItem.guid,
            MediaItem.media_type,
            MediaItem.content_rating,
            MediaItem.min_age,
            MediaItem.inherited_min_age,
            case((MediaItem.media_type == MediaType.GAMES, MediaItem.extra_data)).label(
                "extra_data"
            ),
        ).where(MediaItem.guid.in_(guids))
    )
    result = {}
    for item in rows:
        if can_read_media(user, permissions, item):
            result[item.guid] = {
                "content_rating": item.content_rating,
                "min_age": item.min_age,
                "local": item.media_type == MediaType.GAMES
                and configured_game_start(item),
            }
    if not result:
        return {}
    members = _members(list(result), user, permissions)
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
        .where(MediaFile.file_path != "")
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
    await _add_downloads(db, user, members, result)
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
