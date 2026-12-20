"""Policy shared by Smart Play, availability, requests and the existing download worker."""

import logging
from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import UUID, uuid4

from fastapi import HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from streamarr.modules.acquisition.models.media_watch import MediaCase, MediaWatch
from streamarr.modules.acquisition.services.quality_profile import plugin_key_for
from streamarr.modules.media.models.media import MediaFile, MediaItem
from streamarr.modules.notifications.models.notification import Notification
from streamarr.modules.settings.services.store import SettingsService
from streamarr.modules.users.models.group import UserGroupLink
from streamarr.modules.users.models.user import User

logger = logging.getLogger(__name__)
KEY = "automation.media_policy"
ACTIVE = ("pending", "approved", "queued", "waiting")


class Assignment(BaseModel):
    category: Literal["MOVIES", "SHOWS", "*"] = "*"
    contains: str = Field(max_length=100, min_length=1)
    tag: str = Field(max_length=60, min_length=1)
    profile: Literal["inherit", "standard", "favorites"] = "inherit"


class Quota(BaseModel):
    subject: UUID
    movies: int = Field(0, ge=0, le=10000)
    episodes: int = Field(0, ge=0, le=10000)


class Policy(BaseModel):
    quotas: list[Quota] = Field(default_factory=list, max_length=500)
    movie_limit: int = Field(0, ge=0, le=10000)
    show_limit: int = Field(0, ge=0, le=10000)
    days: int = Field(30, ge=1, le=365)
    approve_groups: list[UUID] = Field(default_factory=list)
    uhd_groups: list[UUID] = Field(default_factory=list)
    assignments: list[Assignment] = Field(default_factory=list, max_length=100)
    import_mode: Literal["register", "library", "hardlink"] = "register"


async def policy(db):
    settings = SettingsService(db)
    raw = await settings.get(KEY, {})
    return Policy.model_validate(raw if isinstance(raw, dict) else {})


def category(item):
    return plugin_key_for(item.media_type)


async def instant(db, item):
    key = category(item)
    if not key:
        return True
    return (
        await SettingsService(db).get(
            f"plugin.{key.lower()}.enable_on_demand_downloads", True
        )
    ) is not False


def assignment(item, rules):
    tags = []
    profile = "inherit"
    data = item.extra_data if isinstance(item.extra_data, dict) else {}
    text = " ".join(
        map(
            str,
            [
                item.title,
                item.original_title,
                data.get("original_language"),
                data.get("genres"),
                data.get("studio"),
            ],
        )
    ).casefold()
    for rule in rules:
        if rule.category in ("*", category(item)) and rule.contains.casefold() in text:
            tags.append(rule.tag)
            if rule.profile != "inherit":
                profile = rule.profile
    return tags, profile


def note(case, actor, text):
    case.thread = [
        *(case.thread or []),
        {
            "at": datetime.now(UTC).isoformat(),
            "status": case.status,
            "text": text,
            "author": str(actor) if actor else None,
        },
    ]


def notify(db, case, title):
    db.add(
        Notification(
            user_id=case.user_guid,
            subject=title[:500],
            message=f"{case.kind} · {case.status} " + case.thread[-1]["text"][:450],
        )
    )


async def _validate_submission(db, item, request, quality):
    if request and (
        await instant(db, item)
        or category(item) not in ("MOVIES", "SHOWS", "MUSIC", "BOOKS", "GAMES")
    ):
        raise HTTPException(409, "Instant Download")
    if item.media_type.value in ("SHOWS", "SEASONS", "ARTISTS", "ALBUMS"):
        raise HTTPException(422, "Select a playable title")
    if quality != "auto" and item.media_type.value not in ("MOVIES", "EPISODES"):
        raise HTTPException(422, "Video only")
    if request:
        import asyncio
        from pathlib import Path

        for file in (
            await db.scalars(select(MediaFile).filter_by(media_item_guid=item.guid))
        ).all():
            if await asyncio.to_thread(Path(file.file_path).is_file) and (
                quality == "auto" or quality == file_quality(file)
            ):
                raise HTTPException(409, "Already available")


def _request_limit(cfg: Policy, user_id: UUID, groups: set[UUID], library: str) -> int:
    if library not in ("MOVIES", "SHOWS"):
        return 0
    # Personal quotas take precedence. Within one tier zero means unlimited.
    for subjects in ({user_id}, groups):
        values = [
            q.movies if library == "MOVIES" else q.episodes
            for q in cfg.quotas
            if q.subject in subjects
        ]
        if values:
            return 0 if 0 in values else max(values)
    return cfg.movie_limit if library == "MOVIES" else cfg.show_limit


async def _request_status(db, user, item, quality):
    status = "pending"
    cfg = await policy(db)
    groups = set(
        await db.scalars(select(UserGroupLink.group_id).filter_by(user_id=user.guid))
    )
    if user.is_superuser or groups.intersection(
        cfg.uhd_groups if quality == "4k" else cfg.approve_groups
    ):
        status = "approved"
    limit = _request_limit(cfg, user.guid, groups, category(item))
    if limit and not user.is_superuser:
        count = await db.scalar(
            select(func.count())
            .select_from(MediaCase)
            .join(MediaItem, MediaItem.guid == MediaCase.media_item_guid)
            .where(
                MediaCase.kind == "request",
                MediaCase.user_guid == user.guid,
                MediaCase.created_at >= datetime.now(UTC) - timedelta(days=cfg.days),
                MediaCase.status.notin_(("declined", "cancelled")),
                MediaItem.media_type == item.media_type,
            )
        )
        if count >= limit:
            raise HTTPException(429, "Request quota reached")
    watch = await db.scalar(
        select(MediaWatch).filter_by(user_guid=user.guid, media_item_guid=item.guid)
    )
    if not watch:
        db.add(
            MediaWatch(
                guid=uuid4(),
                user_guid=user.guid,
                media_item_guid=item.guid,
            )
        )
    return status


async def submit(db, user, item, kind, text, quality="auto"):
    # Serialize the quota and duplicate check for this requester.
    await db.scalar(select(User.guid).where(User.guid == user.guid).with_for_update())
    request = kind == "request"
    await _validate_submission(db, item, request, quality)
    duplicate = await db.scalar(
        select(MediaCase)
        .filter_by(
            user_guid=user.guid, media_item_guid=item.guid, kind=kind, quality=quality
        )
        .where(MediaCase.status.in_(ACTIVE))
    )
    if duplicate:
        if not request and text.strip() and text != duplicate.thread[-1]["text"]:
            note(duplicate, user.guid, text)
            await db.commit()
        return duplicate
    status = await _request_status(db, user, item, quality) if request else "pending"
    case = MediaCase(
        media_item_guid=item.guid,
        user_guid=user.guid,
        kind=kind,
        status=status,
        quality=quality,
    )
    note(case, user.guid, text)
    db.add(case)
    notify(db, case, item.title)
    record(db, item.guid, kind, kind + " · " + status)
    for admin in await db.scalars(
        select(User.guid).where(User.is_superuser.is_(True), User.guid != user.guid)
    ):
        db.add(
            Notification(
                user_id=admin,
                subject=item.title[:500],
                message=f"{kind} · {status} · {quality}",
            )
        )
    if status == "approved":
        await enqueue(db, case)
    else:
        await db.commit()
    return case


async def enqueue(db, case):
    # The approved case is the durable outbox entry. A crash before dispatch
    # or a broker outage leaves it eligible for the scheduled dispatcher.
    await db.commit()
    await dispatch_approved(db, case.guid)


async def dispatch_approved(db, guid):
    from streamarr.modules.acquisition.tasks import acquire_request

    case = await db.scalar(
        select(MediaCase)
        .filter_by(guid=guid, kind="request", status="approved")
        .with_for_update(skip_locked=True)
        .execution_options(populate_existing=True)
    )
    if case is None:
        return False
    item = await db.get(MediaItem, case.media_item_guid)
    # Keep the row locked through publish. The worker takes the same lock,
    # so it cannot consume a message before the queued transition commits.
    dispatch_id = str(uuid4())
    try:
        await acquire_request.kiq(str(case.guid), dispatch_id)
    except Exception:
        logger.exception("Broker unavailable for request %s; retrying later", guid)
        case.updated_at = datetime.now(UTC)
        await db.commit()
        return False
    case.status = "queued"
    note(case, None, "")
    case.dispatch_id = UUID(dispatch_id)
    notify(db, case, item.title)
    await db.commit()
    return True


async def retry_approved(db):
    ids = list(
        await db.scalars(
            select(MediaCase.guid)
            .filter_by(status="approved", kind="request")
            .order_by(MediaCase.updated_at, MediaCase.guid)
            .limit(25)
        )
    )
    count = 0
    for guid in ids:
        count += await dispatch_approved(db, guid)
    return count


async def complete(db, item_id):
    item = await db.get(MediaItem, item_id)
    if not item:
        return
    files = (
        await db.scalars(select(MediaFile).filter_by(media_item_guid=item.guid))
    ).all()
    if not files:
        return
    qualities = {file_quality(f) for f in files}
    notified = set()
    outstanding = set()
    for case in await db.scalars(
        select(MediaCase)
        .filter_by(media_item_guid=item.guid, kind="request")
        .where(MediaCase.status.in_(ACTIVE))
    ):
        if case.quality not in qualities | {"auto"}:
            outstanding.add(case.user_guid)
            continue
        case.status = "available"
        note(case, None, "")
        notify(db, case, item.title)
        notified.add(case.user_guid)
    for watch in await db.scalars(
        select(MediaWatch).filter_by(media_item_guid=item.guid)
    ):
        if watch.user_guid in outstanding:
            continue
        if watch.user_guid not in notified:
            db.add(
                Notification(
                    user_id=watch.user_guid,
                    subject=item.title[:500],
                    message="Available",
                )
            )
        await db.delete(watch)
    await db.commit()


def record(db, guid, event, message):
    """Keep the per-title audit trail independent of transient download rows."""
    from streamarr.modules.admin.models.activity_log import ActivityLog

    db.add(
        ActivityLog(
            entity_type="media_item",
            entity_guid=guid,
            event_type="media." + event,
            message=message[:1000],
        )
    )


def file_quality(f):
    if (f.height or 0) >= 1800 or (f.width or 0) >= 3800:
        return "4k"
    if (f.height or 0) >= 720 or (f.width or 0) >= 1280:
        return "hd"
    return "sd"


async def failed(db, guid):
    item = await db.get(MediaItem, guid)
    if not item:
        return
    record(db, guid, "failure", "Download failed")
    for case in await db.scalars(
        select(MediaCase).filter_by(
            media_item_guid=guid, kind="request", status="queued"
        )
    ):
        case.status = "waiting"
        note(case, None, "Download failed")
        notify(db, case, item.title)


async def transition(
    db, case: MediaCase, item: MediaItem, actor_guid: UUID, action: str, text: str
):
    """Apply a validated action on a locked thread after the API authorizes the actor."""
    if action not in {"approve", "decline", "cancel", "resolve", "comment"}:
        raise HTTPException(422)
    if case.status not in ("pending", "waiting"):
        raise HTTPException(409)
    if action in ("approve", "decline") and case.kind != "request":
        raise HTTPException(422)
    if action == "resolve" and case.kind == "request":
        raise HTTPException(422)
    if action == "comment" and not text.strip():
        raise HTTPException(422)
    case.status = {
        "approve": "approved",
        "decline": "declined",
        "cancel": "cancelled",
        "resolve": "resolved",
    }.get(action, case.status)
    note(case, actor_guid, text)
    notify(db, case, item.title)
    if action == "approve":
        await enqueue(db, case)
    else:
        await db.commit()
