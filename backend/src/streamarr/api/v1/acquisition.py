"""User review threads and administration of the existing acquisition pipeline."""

from datetime import UTC, datetime, date, timedelta
from pathlib import Path
from typing import Literal
from uuid import UUID
from fastapi import APIRouter, HTTPException, Query
from sqlalchemy import select
from pydantic import BaseModel, Field
from streamarr.api.dependencies import (
    CurrentUser,
    CurrentSuperuser,
    DatabaseSession,
    UserPermissionsDep,
)
from streamarr.api.v1._fs_roots import get_allowed_roots, is_under_allowed
from streamarr.models.media import MediaItem, MediaRelease, MediaReleaseLink, MediaFile
from streamarr.models.media_watch import MediaCase, ArchivedFile
from streamarr.models.activity_log import ActivityLog
from streamarr.models.downloads import Download
from streamarr.models.group import Group
from streamarr.models.user import User
from streamarr.services.media_access import get_visible_media_item, can_read_media
from streamarr.services import acquisition as ac
from streamarr.services.settings import SettingsService
from streamarr.services.auto_download import AutoDownloadService
from streamarr.services.media import MediaService
from streamarr.services.monitoring import MonitoringService, configure_monitor
from streamarr.services.quality_profile import QualityProfileService
from streamarr.services.video_import import restore

router = APIRouter()


class Request(BaseModel):
    quality: Literal["auto", "hd", "4k"] = "auto"
    text: str = Field("", max_length=1500)


class Update(BaseModel):
    action: Literal["approve", "decline", "resolve", "comment", "cancel"]
    text: str = Field("", max_length=1500)


class Monitor(BaseModel):
    mode: Literal[
        "all", "future", "missing", "existing", "first", "last", "pilot", "none"
    ]
    series_type: Literal["standard", "anime", "daily"] = "standard"
    specials: bool = False
    mapping: dict[str, tuple[int, int]] = Field(default_factory=dict, max_length=2000)
    offset: int = Field(0, ge=-10000, le=10000)


class Manual(BaseModel):
    path: str = Field(min_length=1, max_length=4096)


@router.post("/item/{guid}/requests")
async def request(
    guid: UUID,
    body: Request,
    db: DatabaseSession,
    user: CurrentUser,
    permissions: UserPermissionsDep,
):
    item = await get_visible_media_item(db, guid, user, permissions)
    return await ac.submit(db, user, item, "request", body.text, body.quality)


async def display_title(db, item, user, permissions):
    if item.media_type.value == "EPISODES" and item.parent_guid:
        season = await db.get(MediaItem, item.parent_guid)
        show = (
            await db.get(MediaItem, season.parent_guid)
            if season and season.parent_guid
            else None
        )
        if show and can_read_media(user, permissions, show):
            return f"{show.title} · S{season.sequence_number}E{item.sequence_number} · {item.title}"
    return item.title


@router.get("/cases")
async def cases(
    db: DatabaseSession,
    user: CurrentUser,
    permissions: UserPermissionsDep,
    offset: int = Query(0, ge=0),
):
    q = (
        select(MediaCase, MediaItem, User.preferred_username)
        .join(MediaItem, MediaItem.guid == MediaCase.media_item_guid)
        .join(User, User.guid == MediaCase.user_guid)
    )
    if not user.is_superuser:
        q = q.where(MediaCase.user_guid == user.guid)
    rows = await db.execute(
        q.order_by(MediaCase.updated_at.desc(), MediaCase.guid)
        .offset(offset)
        .limit(100)
    )
    return [
        {
            "case": c,
            "title": await display_title(db, i, user, permissions),
            "user": name,
        }
        for c, i, name in rows
        if can_read_media(user, permissions, i)
    ]


@router.post("/cases/{guid}")
async def update(
    guid: UUID,
    body: Update,
    db: DatabaseSession,
    user: CurrentUser,
    permissions: UserPermissionsDep,
):
    case = await db.scalar(select(MediaCase).filter_by(guid=guid).with_for_update())
    if not case or (not user.is_superuser and case.user_guid != user.guid):
        raise HTTPException(404)
    item = await get_visible_media_item(db, case.media_item_guid, user, permissions)
    action = body.action
    if action not in ("comment", "cancel") and not user.is_superuser:
        raise HTTPException(403)
    if case.status not in ("pending", "waiting"):
        raise HTTPException(409)
    if action in ("approve", "decline") and case.kind != "request":
        raise HTTPException(422)
    if action == "resolve" and case.kind == "request":
        raise HTTPException(422)
    if action == "comment" and not body.text.strip():
        raise HTTPException(422)
    case.status = {
        "approve": "approved",
        "decline": "declined",
        "cancel": "cancelled",
        "resolve": "resolved",
    }.get(action, case.status)
    ac.note(case, user.guid, body.text)
    ac.notify(db, case, item.title)
    if action == "approve":
        await ac.enqueue(db, case, item)
    else:
        await db.commit()
    return case


@router.get("/policy")
async def settings(db: DatabaseSession, user: CurrentSuperuser):
    cfg = await ac.policy(db)
    cfg.import_mode = await SettingsService(db).get(
        "automation.import_mode", "register"
    )
    return {
        "policy": cfg,
        "groups": [
            dict(r)
            for r in (await db.execute(select(Group.guid, Group.name))).mappings()
        ],
        "users": [
            {"guid": u.guid, "name": u.preferred_username or u.first_name}
            for u in await db.scalars(select(User))
        ],
    }


@router.put("/policy")
async def save(body: ac.Policy, db: DatabaseSession, user: CurrentSuperuser):
    await SettingsService(db).set_many(
        {
            ac.KEY: body.model_dump(mode="json"),
            "automation.import_mode": body.import_mode,
        }
    )
    await db.commit()
    return body


@router.put("/item/{guid}/monitor")
async def monitor(
    guid: UUID, body: Monitor, db: DatabaseSession, user: CurrentSuperuser
):
    item = await db.get(MediaItem, guid)
    if not item or item.media_type.value not in ("SHOWS", "MOVIES"):
        raise HTTPException(422)
    import re

    if any(
        not re.fullmatch(r"[0-9]{1,3}x[0-9]{1,4}", k) or min(v) < 0
        for k, v in body.mapping.items()
    ):
        raise HTTPException(422, "Invalid episode mapping")
    count = await configure_monitor(
        db,
        item,
        {**body.model_dump(mode="json"), "since": datetime.now(UTC).isoformat()},
    )
    await db.commit()
    return {"monitored": count}


async def explain(db, item):
    params = await AutoDownloadService(db)._resolve_scoring_params(item, None)
    decisions = {}
    best = (
        await MediaService(db).select_best_release(
            item, item.releases, decisions=decisions, require_links=True, **params
        )
        if item.releases
        else None
    )
    return best, decisions


@router.get("/item/{guid}")
async def detail(guid: UUID, db: DatabaseSession, user: CurrentSuperuser):
    item = await AutoDownloadService(db)._load_media_item(guid)
    if not item:
        raise HTTPException(404)
    _, decisions = await explain(db, item)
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


@router.post("/item/{guid}/import")
async def manual(guid: UUID, body: Manual, db: DatabaseSession, user: CurrentSuperuser):
    from streamarr.libraries import get_plugin_instance
    from streamarr.services.download import DownloadService

    item = await db.get(MediaItem, guid)
    if not item or item.media_type.value not in ("EPISODES", "MOVIES"):
        raise HTTPException(422)
    path = Path(body.path).resolve()
    if not is_under_allowed(path, await get_allowed_roots(SettingsService(db))):
        raise HTTPException(403)
    if not path.is_file() or not DownloadService(db).is_valid_video_file(path):
        raise HTTPException(422, "Invalid file")
    if await db.scalar(select(MediaFile.guid).filter_by(file_path=str(path))):
        raise HTTPException(409, "Already imported")
    result = await get_plugin_instance(ac.category(item)).handle_completed_download(
        download_context={"media_item": item, "manual": True, "release_metadata": {}},
        files=[path],
        db=db,
    )
    if not result.get("success"):
        raise HTTPException(422, "Import failed")
    ac.record(db, guid, "manual_import", "Import · " + path.name)
    await ac.complete(db, guid)
    return {"success": True}


@router.get("/trash")
async def trash(db: DatabaseSession, user: CurrentSuperuser):
    return [
        {"guid": r.guid, "title": r.original, "at": r.created_at}
        for r in await db.scalars(
            select(ArchivedFile).order_by(ArchivedFile.created_at.desc())
        )
    ]


@router.post("/trash/{guid}")
async def undelete(guid: UUID, db: DatabaseSession, user: CurrentSuperuser):
    r = await db.scalar(select(ArchivedFile).filter_by(guid=guid).with_for_update())
    if not r:
        raise HTTPException(404)
    try:
        await restore(db, r)
    except (ValueError, OSError) as exc:
        raise HTTPException(409, "Restore path unavailable") from exc
    return {"success": True}


@router.get("/overview/{mode}")
async def overview(
    mode: Literal["calendar", "missing", "upgrades"],
    db: DatabaseSession,
    user: CurrentUser,
    permissions: UserPermissionsDep,
    start: date | None = None,
    offset: int = Query(0, ge=0),
):
    from streamarr.services.media_access import allowed_media_types_for_permissions

    if mode != "calendar" and not user.is_superuser:
        raise HTTPException(403)
    service = MonitoringService(db)
    rows = []
    if mode == "calendar":
        begin = datetime.combine(start or datetime.now(UTC).date(), datetime.min.time())
        query = select(MediaItem)
        types = allowed_media_types_for_permissions(user, permissions)
        if types is not None:
            query = query.where(MediaItem.media_type.in_(types))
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
        source = (
            service.iter_missing_monitored_leaves()
            if mode == "missing"
            else service.iter_monitored_leaves()
        )
        items = []
        async for i in source:
            if offset:
                offset -= 1
            else:
                items.append(i)
            if len(items) >= 100:
                break
    quality = QualityProfileService(db)
    for i in items:
        candidate = None
        if mode == "upgrades":
            current = await quality.best_existing_file(i.guid)
            if current is None:
                continue
            loaded = await AutoDownloadService(db)._load_media_item(i.guid)
            best, _ = await explain(db, loaded)
            if not best or not await quality.is_upgrade_wanted(
                i, best, current_file=current
            ):
                continue
            candidate = best.title
        if not can_read_media(user, permissions, i):
            continue
        title = await display_title(db, i, user, permissions)
        rows.append(
            {
                "title": title,
                "at": i.release_date,
                "guid": i.guid,
                "candidate": candidate,
            }
        )
    return {"rows": rows, "more": len(items) == 100}
