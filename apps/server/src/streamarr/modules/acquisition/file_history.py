"""Admin file timeline. Read existing source records without loading their probe data."""

import json
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import exists, func, literal, select, union_all
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from streamarr.modules.acquisition.models.media_watch import ArchivedFile
from streamarr.modules.acquisition.queries import episode_titles
from streamarr.modules.acquisition.services.events import FILE_EVENTS
from streamarr.modules.admin.models.activity_log import ActivityLog
from streamarr.modules.collections.services.favorite_scope import subtree
from streamarr.modules.downloads.models.downloads import Download
from streamarr.modules.media.models.media import (
    MediaFile,
    MediaItem,
    MediaRelease,
    MediaReleaseLink,
)
from streamarr.modules.storage.models import FileRetention
from streamarr.modules.users.models.user import User


class FileEvent(BaseModel):
    guid: UUID
    media_item_guid: UUID
    title: str
    at: datetime
    event: str
    name: str | None = None
    status: str | None = None
    saved_bytes: int | None = None
    transcoded: bool | None = None
    original_codec: str | None = None
    codec: str | None = None
    audio_removed: int | None = None
    subtitles_removed: int | None = None
    restore_until: datetime | None = None


class FileHistory(BaseModel):
    items: list[FileEvent]
    total: int
    restorable: int


def _recorded(guid, *events):
    return exists().where(
        ActivityLog.entity_type == "media_item",
        ActivityLog.entity_guid == guid,
        ActivityLog.event_type.in_(events),
    )


def _timeline(ids):
    logs = select(
        ActivityLog.guid,
        ActivityLog.entity_guid.label("item"),
        ActivityLog.created_at.label("at"),
        ActivityLog.event_type.label("event"),
        ActivityLog.message.label("name"),
        ActivityLog.extra_data.label("details"),
    ).where(
        ActivityLog.entity_type == "media_item",
        ActivityLog.entity_guid.in_(ids),
        ActivityLog.event_type.in_(FILE_EVENTS),
    )
    # FileRetention is the durable deletion receipt. A pending mark, including
    # one cancelled by another user's favorite, is never a successful removal.
    removed = select(
        FileRetention.file_guid,
        FileRetention.media_item_guid,
        FileRetention.removed_at,
        literal("favorite_cleanup"),
        FileRetention.file_path,
        literal(None),
    ).where(
        FileRetention.media_item_guid.in_(ids), FileRetention.removed_at.is_not(None)
    )
    # Older scans did not emit an event. Only supply a fallback where there
    # is no recorded import for this title, never invent a download or a date.
    inventory = select(
        MediaFile.guid,
        MediaFile.media_item_guid,
        func.coalesce(MediaFile.imported_at, MediaFile.created_at),
        literal("inventory"),
        MediaFile.file_path,
        literal(None),
    ).where(
        MediaFile.media_item_guid.in_(ids),
        ~_recorded(
            MediaFile.media_item_guid,
            "media.import",
            "media.manual_import",
            "media.scan",
            "media.restore",
        ),
    )
    # Manual and pre-existing jobs may not have a durable queue event.
    jobs = (
        select(
            Download.guid,
            MediaRelease.media_item_guid,
            Download.created_at,
            literal("job"),
            Download.title,
            Download.status,
        )
        .join(
            MediaReleaseLink, MediaReleaseLink.guid == Download.media_release_link_guid
        )
        .join(MediaRelease, MediaRelease.guid == MediaReleaseLink.media_release_guid)
        .where(
            MediaRelease.media_item_guid.in_(ids),
            Download.created_at.is_not(None),
            ~_recorded(MediaRelease.media_item_guid, "media.download").where(
                ActivityLog.message == literal("Download · ") + Download.title
            ),
        )
    )
    return union_all(logs, removed, inventory, jobs).subquery()


def _archives(ids):
    return (
        select(
            ArchivedFile.guid,
            ArchivedFile.media_item_guid.label("item"),
            ArchivedFile.created_at.label("at"),
            ArchivedFile.original.label("name"),
            ArchivedFile.restore_until,
            ArchivedFile.optimization["saved_bytes"].as_integer().label("saved_bytes"),
        )
        .where(
            ArchivedFile.media_item_guid.in_(ids),
            ArchivedFile.optimization.is_(None)
            | ArchivedFile.optimization["state"]
            .as_string()
            .in_(("ready", "superseded")),
        )
        .subquery()
    )


def _as_utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _event(row, title: str, restorable: bool) -> FileEvent:
    result = FileEvent(
        guid=row.guid,
        media_item_guid=row.item,
        title=title,
        at=_as_utc(row.at),
        event="archive" if restorable else row.event.removeprefix("media."),
    )
    if restorable:
        result.name = Path(row.name).name
        result.restore_until = _as_utc(row.restore_until) if row.restore_until else None
        result.saved_bytes = row.saved_bytes
    elif result.event in {"inventory", "favorite_cleanup"}:
        result.name = Path(row.name).name
    elif result.event == "job":
        result.name, result.status = row.name, row.details
    elif result.event == "optimize":
        try:
            details = json.loads(row.details or "{}")
        except ValueError:
            details = {}
        if isinstance(details, dict):
            for key in (
                "saved_bytes",
                "subtitles_removed",
                "audio_removed",
                "original_codec",
                "codec",
                "transcoded",
                "name",
            ):
                if key in details:
                    setattr(result, key, details[key])
    else:
        # Legacy events contain a short English verb and the display value.
        result.name = row.name.partition(" · ")[2] or None
    return result


async def history(
    db: AsyncSession,
    user: User,
    guid: UUID,
    *,
    restorable: bool,
    page: int,
    per_page: int,
) -> FileHistory:
    tree = subtree(MediaItem.guid == guid)
    ids = select(tree.c.guid)
    archived = _archives(ids)
    count = await db.scalar(select(func.count()).select_from(archived)) or 0
    source = archived if restorable else _timeline(ids)
    query = (
        select(source, MediaItem, func.count().over().label("matches"))
        .join(MediaItem, MediaItem.guid == source.c.item)
        .options(
            load_only(
                MediaItem.guid,
                MediaItem.title,
                MediaItem.media_type,
                MediaItem.sequence_number,
                MediaItem.parent_guid,
            )
        )
        .order_by(source.c.at.desc(), source.c.guid)
        .offset((page - 1) * per_page)
        .limit(per_page)
    )
    rows = (await db.execute(query)).all()
    titles = await episode_titles(db, [row.MediaItem for row in rows], user, None)
    if rows:
        total = rows[0].matches
    elif page == 1 or restorable:
        total = count if restorable else 0
    else:
        total = await db.scalar(select(func.count()).select_from(source)) or 0
    return FileHistory(
        total=total,
        restorable=count,
        items=[
            _event(row, titles.get(row.item, row.MediaItem.title), restorable)
            for row in rows
        ],
    )
