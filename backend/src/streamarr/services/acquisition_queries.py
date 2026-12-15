"""Read-side queries for media requests and the acquisition calendar."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import aliased

from streamarr.models.activity_log import ActivityLog
from streamarr.models.downloads import Download
from streamarr.models.media import (
    MediaFile,
    MediaItem,
    MediaRelease,
    MediaReleaseLink,
    MediaType,
)
from streamarr.models.media_watch import MediaCase
from streamarr.models.user import User
from streamarr.services import acquisition as ac
from streamarr.services.auto_download import AutoDownloadService
from streamarr.services.media_access import (
    allowed_media_types_for_permissions,
    can_read_media,
    max_age_for_user,
)
from streamarr.services.monitoring import MonitoringService
from streamarr.services.quality_profile import QualityProfileService
from streamarr.utils.age_rating import age_filter_clause


def visible_items(query, user, permissions):
    types = allowed_media_types_for_permissions(user, permissions)
    if types is not None:
        query = query.where(MediaItem.media_type.in_(types))
    return query.where(age_filter_clause(max_age_for_user(user)))


async def episode_titles(db, items, user, permissions):
    parents = {
        i.parent_guid
        for i in items
        if i.media_type == MediaType.EPISODES and i.parent_guid
    }
    if not parents:
        return {}
    season = aliased(MediaItem)
    rows = await db.execute(
        select(season.guid, season.sequence_number, MediaItem)
        .select_from(season)
        .join(MediaItem, MediaItem.guid == season.parent_guid)
        .where(season.guid.in_(parents))
    )
    shows = {
        guid: (number, show.title)
        for guid, number, show in rows
        if can_read_media(user, permissions, show)
    }
    titles = {}
    for item in items:
        if item.media_type == MediaType.EPISODES and item.parent_guid in shows:
            number, title = shows[item.parent_guid]
            titles[item.guid] = (
                f"{title} · S{number}E{item.sequence_number} · {item.title}"
            )
    return titles


async def cases_page(db, user, permissions, offset):
    query = (
        select(MediaCase, MediaItem, User.preferred_username)
        .join(MediaItem, MediaItem.guid == MediaCase.media_item_guid)
        .join(User, User.guid == MediaCase.user_guid)
    )
    if not user.is_superuser:
        query = query.where(MediaCase.user_guid == user.guid)
    rows = (
        await db.execute(
            visible_items(query, user, permissions)
            .order_by(MediaCase.updated_at.desc(), MediaCase.guid)
            .offset(offset)
            .limit(100)
        )
    ).all()
    titles = await episode_titles(db, [item for _, item, _ in rows], user, permissions)
    return [
        {"case": case, "title": titles.get(item.guid, item.title), "user": name}
        for case, item, name in rows
        if can_read_media(user, permissions, item)
    ]


async def item_detail(db, guid):
    item, _, decisions = await AutoDownloadService(db).explain_selection(guid)
    if not item:
        return None
    events = [
        {"at": e.created_at, "message": e.message}
        for e in await db.scalars(
            select(ActivityLog)
            .filter_by(entity_guid=guid)
            .order_by(ActivityLog.created_at.desc())
            .limit(250)
        )
    ]
    if item.last_searched_at and not any(
        e["message"].startswith("Search ·") for e in events
    ):
        events.append({"at": item.last_searched_at, "message": "Search"})
    for d in await db.scalars(
        select(Download)
        .join(
            MediaReleaseLink, MediaReleaseLink.guid == Download.media_release_link_guid
        )
        .join(MediaRelease, MediaRelease.guid == MediaReleaseLink.media_release_guid)
        .where(MediaRelease.media_item_guid == guid)
    ):
        events.append({"at": d.created_at, "message": d.title + " · " + d.status})
    for f in await db.scalars(select(MediaFile).filter_by(media_item_guid=guid)):
        events.append(
            {
                "at": f.imported_at or f.created_at,
                "message": "Import · " + (f.file_name or Path(f.file_path).name),
            }
        )
    return {
        "decisions": decisions,
        "history": sorted(events, key=lambda e: str(e["at"]), reverse=True),
        "monitor": (item.extra_data or {}).get("monitoring"),
        "tags": ac.assignment(item, (await ac.policy(db)).assignments)[0],
    }


async def overview(db, mode, user, permissions, start, offset):
    service = MonitoringService(db)
    rows = []
    if mode == "calendar":
        begin = datetime.combine(start or datetime.now(UTC).date(), datetime.min.time())
        query = visible_items(select(MediaItem), user, permissions)
        items = (
            await db.scalars(
                query.where(
                    MediaItem.release_date >= begin,
                    MediaItem.release_date < begin + timedelta(days=31),
                )
                .order_by(MediaItem.release_date, MediaItem.guid)
                .offset(offset)
                .limit(100)
            )
        ).all()
    else:
        items = await service.monitored_page(offset, missing=mode == "missing")
    titles = await episode_titles(db, items, user, permissions)
    quality = QualityProfileService(db)
    selector = AutoDownloadService(db)
    for i in items:
        candidate = None
        if mode == "upgrades":
            current = quality.best_loaded_file(i.files)
            if current is None:
                continue
            best, _ = await selector.rank_loaded(i)
            if not best or not await quality.is_upgrade_wanted(
                i, best, current_file=current
            ):
                continue
            candidate = best.title
        if not can_read_media(user, permissions, i):
            continue
        title = titles.get(i.guid, i.title)
        rows.append(
            {
                "title": title,
                "at": i.release_date,
                "guid": i.guid,
                "candidate": candidate,
            }
        )
    return {"rows": rows, "more": len(items) == 100}
