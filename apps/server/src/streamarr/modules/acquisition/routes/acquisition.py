"""User review threads and administration of the existing acquisition pipeline."""

import asyncio
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select

from streamarr.api.dependencies import (
    CurrentSuperuser,
    CurrentUser,
    DatabaseSession,
    UserPermissionsDep,
)
from streamarr.infrastructure.observability.monitoring import configure_monitor
from streamarr.infrastructure.storage.roots import get_allowed_roots, is_under_allowed
from streamarr.modules.acquisition import queries as queries
from streamarr.modules.acquisition.models.media_watch import ArchivedFile, MediaCase
from streamarr.modules.acquisition.services import acquisition as ac
from streamarr.modules.libraries.services.video_import import restore
from streamarr.modules.media.models.media import MediaFile, MediaItem
from streamarr.modules.media.services.media_access import get_visible_media_item
from streamarr.modules.settings.services.store import SettingsService
from streamarr.modules.users.models.group import Group
from streamarr.modules.users.models.user import User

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


@router.get("/cases")
async def cases(
    db: DatabaseSession,
    user: CurrentUser,
    permissions: UserPermissionsDep,
    offset: int = Query(0, ge=0),
):
    return await queries.cases_page(db, user, permissions, offset)


@router.post("/cases/{guid}")
async def update(
    guid: UUID,
    body: Update,
    db: DatabaseSession,
    user: CurrentUser,
    permissions: UserPermissionsDep,
):
    return await update_case(
        guid, body, db, user, permissions, own_only=not user.is_superuser
    )


async def update_case(
    guid: UUID,
    body: Update,
    db: DatabaseSession,
    user: CurrentUser,
    permissions: UserPermissionsDep,
    *,
    own_only: bool,
):
    case = await db.scalar(select(MediaCase).filter_by(guid=guid).with_for_update())
    if not case or (own_only and case.user_guid != user.guid):
        raise HTTPException(404)
    item = await get_visible_media_item(db, case.media_item_guid, user, permissions)
    action = body.action
    if action not in ("comment", "cancel") and own_only:
        raise HTTPException(403)
    await ac.transition(db, case, item, user.guid, action, body.text)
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


@router.get("/item/{guid}")
async def detail(guid: UUID, db: DatabaseSession, user: CurrentSuperuser):
    result = await queries.item_detail(db, guid)
    if result is None:
        raise HTTPException(404)
    return result


@router.post("/item/{guid}/import")
async def manual(guid: UUID, body: Manual, db: DatabaseSession, user: CurrentSuperuser):
    from streamarr.modules.downloads.services.download import DownloadService
    from streamarr.modules.libraries.types import get_plugin_instance

    item = await db.get(MediaItem, guid)
    if not item or item.media_type.value not in ("EPISODES", "MOVIES"):
        raise HTTPException(422)
    path = await asyncio.to_thread(Path(body.path).resolve)
    if not is_under_allowed(path, await get_allowed_roots(SettingsService(db))):
        raise HTTPException(403)
    if not await asyncio.to_thread(DownloadService(db).is_valid_video_file, path):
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
    if mode != "calendar" and not user.is_superuser:
        raise HTTPException(403)
    return await queries.overview(db, mode, user, permissions, start, offset)
