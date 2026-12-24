"""Authorized read models for requests, playback issues and monitored media."""

from pathlib import Path

from sqlalchemy import func, literal, select
from sqlalchemy.orm import aliased

from streamarr.infrastructure.observability.monitoring import MonitoringService
from streamarr.modules.acquisition.models.media_watch import MediaIssue, MediaRequest
from streamarr.modules.acquisition.services import acquisition as ac
from streamarr.modules.acquisition.services.auto_download import AutoDownloadService
from streamarr.modules.admin.models.activity_log import ActivityLog
from streamarr.modules.downloads.models.downloads import Download
from streamarr.modules.media.models.media import (
    MediaFile,
    MediaItem,
    MediaRelease,
    MediaReleaseLink,
    MediaType,
)
from streamarr.modules.media.services.media_access import can_read_media, visible_items
from streamarr.modules.users.models.user import User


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


async def thread_page(
    db,
    model: type[MediaRequest] | type[MediaIssue],
    user,
    permissions,
    offset: int,
    *,
    own_only: bool = False,
):
    query = (
        select(
            model, MediaItem, func.coalesce(User.preferred_username, User.first_name)
        )
        .join(MediaItem, MediaItem.guid == model.media_item_guid)
        .join(User, User.guid == model.user_guid)
    )
    if own_only or not user.is_superuser:
        query = query.where(model.user_guid == user.guid)
    if model is MediaIssue and user.is_superuser and not own_only:
        query = query.add_columns(MediaRelease.title).outerjoin(
            MediaRelease, MediaRelease.guid == MediaIssue.candidate_guid
        )
    else:
        query = query.add_columns(literal(None))
    rows = (
        await db.execute(
            visible_items(query, user, permissions)
            .order_by(model.updated_at.desc(), model.guid)
            .offset(offset)
            .limit(100)
        )
    ).all()
    titles = await episode_titles(
        db, [item for _, item, _, _ in rows], user, permissions
    )
    return [
        {
            "entry": entry,
            "title": titles.get(item.guid, item.title),
            "user": name,
            "candidate": candidate,
        }
        for entry, item, name, candidate in rows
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


async def missing_page(db, user, permissions, offset: int):
    query = MonitoringService(db).missing_query()
    items = (
        await db.scalars(
            visible_items(query, user, permissions).offset(offset).limit(100)
        )
    ).all()
    titles = await episode_titles(db, items, user, permissions)
    return [
        {"title": titles.get(i.guid, i.title), "at": i.release_date, "guid": i.guid}
        for i in items
        if can_read_media(user, permissions, i)
    ]
