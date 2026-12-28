"""User review threads and administration of the existing acquisition pipeline."""

import asyncio
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from streamarr.api.dependencies import (
    CurrentSuperuser,
    CurrentUser,
    DatabaseSession,
    UserPermissionsDep,
)
from streamarr.api.rate_limit import rate_limit
from streamarr.infrastructure.observability.monitoring import configure_monitor
from streamarr.infrastructure.storage.roots import get_allowed_roots, is_under_allowed
from streamarr.modules.acquisition import file_history, queries
from streamarr.modules.acquisition.models.media_watch import (
    ArchivedFile,
    MediaIssue,
    MediaRequest,
)
from streamarr.modules.acquisition.services import acquisition as ac
from streamarr.modules.acquisition.services import (
    issue_actions,
    stream_grants,
    stream_requests,
)
from streamarr.modules.acquisition.services import policy as rules
from streamarr.modules.acquisition.services import requests as media_requests
from streamarr.modules.acquisition.services.events import record
from streamarr.modules.acquisition.services.requests import (
    Issue,
    IssueUpdate,
    Request,
    RequestUpdate,
    update_thread,
)
from streamarr.modules.libraries.services.video_import import restore
from streamarr.modules.media.models.media import MediaFile, MediaItem
from streamarr.modules.media.services.media_access import get_visible_media_item
from streamarr.modules.settings.services.store import SettingsService
from streamarr.modules.users.models.group import Group
from streamarr.modules.users.models.user import User

router = APIRouter()


class ThreadDetails(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    guid: UUID
    media_item_guid: UUID
    status: str
    thread: list[dict]
    created_at: datetime
    updated_at: datetime


class IssueDetails(ThreadDetails):
    reason: str
    automation_state: str | None


class RequestRow(BaseModel):
    title: str
    user: str | None
    entry: ThreadDetails


class IssueRow(RequestRow):
    entry: IssueDetails
    candidate: str | None = None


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


@router.post(
    "/item/{guid}/access",
    dependencies=[
        Depends(
            rate_limit(max_calls=5, window_seconds=300, scope="request_stream_access")
        )
    ],
)
async def request_stream_access(
    guid: UUID,
    db: DatabaseSession,
    user: CurrentUser,
    permissions: UserPermissionsDep,
) -> stream_requests.AccessRow:
    return await stream_requests.submit(db, user, permissions, guid)


@router.post(
    "/time/{library}/{reason}",
    dependencies=[
        Depends(
            rate_limit(max_calls=5, window_seconds=300, scope="request_library_time")
        )
    ],
)
async def request_library_time(
    library: str,
    reason: stream_requests.TimeReason,
    db: DatabaseSession,
    user: CurrentUser,
    permissions: UserPermissionsDep,
) -> stream_requests.AccessRow:
    return await stream_requests.submit_time(db, user, permissions, library, reason)


@router.get("/access")
async def access_requests(
    db: DatabaseSession,
    user: CurrentUser,
    permissions: UserPermissionsDep,
    offset: int = Query(0, ge=0),
    mine: bool = False,
) -> list[stream_requests.AccessRow]:
    if mine and user.is_superuser:
        return []
    return await stream_requests.pending(db, user, permissions, offset)


@router.post("/access/{guid}/finish", status_code=204)
async def finish_access(guid: UUID, db: DatabaseSession, user: CurrentUser) -> None:
    await stream_grants.finish_access(db, user.guid, guid)


@router.post("/access/{guid}")
async def decide_stream_access(
    guid: UUID,
    decision: stream_requests.ReviewDecision,
    db: DatabaseSession,
    admin: CurrentSuperuser,
) -> stream_requests.AccessRow:
    return await stream_requests.decide(db, admin, guid, decision)


@router.post("/item/{guid}/requests", response_model=ThreadDetails)
async def request(
    guid: UUID,
    body: Request,
    db: DatabaseSession,
    user: CurrentUser,
    permissions: UserPermissionsDep,
):
    return await media_requests.request(guid, body, db, user, permissions)


@router.post(
    "/item/{guid}/issues",
    response_model=IssueDetails,
    dependencies=[
        Depends(rate_limit(max_calls=5, window_seconds=300, scope="report_problem"))
    ],
)
async def report_issue(
    guid: UUID,
    body: Issue,
    db: DatabaseSession,
    user: CurrentUser,
    permissions: UserPermissionsDep,
):
    item = await get_visible_media_item(db, guid, user, permissions)
    return await ac.submit_issue(db, user, item, body.reason, body.details or "")


@router.get("/requests", response_model=list[RequestRow])
async def requests(
    db: DatabaseSession,
    user: CurrentUser,
    permissions: UserPermissionsDep,
    offset: int = Query(0, ge=0),
    mine: bool = False,
):
    return await queries.thread_page(
        db, MediaRequest, user, permissions, offset, own_only=mine
    )


@router.get("/issues", response_model=list[IssueRow])
async def issues(
    db: DatabaseSession,
    user: CurrentUser,
    permissions: UserPermissionsDep,
    offset: int = Query(0, ge=0),
    mine: bool = False,
):
    return await queries.thread_page(
        db, MediaIssue, user, permissions, offset, own_only=mine
    )


@router.post("/requests/{guid}", response_model=ThreadDetails)
async def update_request(
    guid: UUID,
    body: RequestUpdate,
    db: DatabaseSession,
    user: CurrentUser,
    permissions: UserPermissionsDep,
):
    return await update_thread(
        guid, body, db, user, permissions, own_only=not user.is_superuser
    )


@router.post("/issues/{guid}", response_model=IssueDetails)
async def update_issue(
    guid: UUID,
    body: IssueUpdate,
    db: DatabaseSession,
    user: CurrentUser,
    permissions: UserPermissionsDep,
):
    return await update_thread(
        guid, body, db, user, permissions, own_only=not user.is_superuser
    )


@router.get("/issue-policy")
async def issue_settings(db: DatabaseSession, user: CurrentSuperuser):
    return await issue_actions.policy(db)


@router.put("/issue-policy")
async def save_issue_settings(
    body: issue_actions.IssuePolicy, db: DatabaseSession, user: CurrentSuperuser
):
    await SettingsService(db).set(issue_actions.KEY, body.model_dump(mode="json"))
    await db.commit()
    return await issue_actions.policy(db)


@router.get("/policy")
async def settings(db: DatabaseSession, user: CurrentSuperuser):
    cfg = await rules.policy(db)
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
async def save(body: rules.Policy, db: DatabaseSession, user: CurrentSuperuser):
    await SettingsService(db).set_many(
        {
            rules.KEY: body.model_dump(mode="json"),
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
    result = await get_plugin_instance(rules.category(item)).handle_completed_download(
        download_context={"media_item": item, "manual": True, "release_metadata": {}},
        files=[path],
        db=db,
    )
    if not result.get("success"):
        raise HTTPException(422, "Import failed")
    record(db, guid, "manual_import", "Import · " + path.name)
    await ac.complete(db, guid)
    return {"success": True}


@router.get(
    "/item/{guid}/history",
    response_model=file_history.FileHistory,
    response_model_exclude_none=True,
)
async def history(
    guid: UUID,
    db: DatabaseSession,
    user: CurrentSuperuser,
    restorable: bool = False,
    page: int = Query(1, ge=1),
    per_page: int = Query(30, ge=1, le=100),
):
    if not await db.scalar(select(MediaItem.guid).where(MediaItem.guid == guid)):
        raise HTTPException(404)
    return await file_history.history(
        db,
        user,
        guid,
        restorable=restorable,
        page=page,
        per_page=per_page,
    )


@router.post("/item/{guid}/history/{archive_guid}/restore")
async def undelete(
    guid: UUID, archive_guid: UUID, db: DatabaseSession, user: CurrentSuperuser
):
    r = await db.scalar(
        select(ArchivedFile)
        .filter_by(guid=archive_guid, media_item_guid=guid)
        .with_for_update()
    )
    if not r:
        raise HTTPException(404)
    try:
        await restore(db, r)
    except (ValueError, OSError) as exc:
        raise HTTPException(409, "Restore path unavailable") from exc
    return {"success": True}
