"""Read-side queries for media requests and the acquisition calendar."""

from sqlalchemy import select
from sqlalchemy.orm import aliased

from streamarr.models.media import MediaItem, MediaType
from streamarr.models.media_watch import MediaCase
from streamarr.models.user import User
from streamarr.services.media_access import (
    allowed_media_types_for_permissions,
    can_read_media,
    max_age_for_user,
)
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
