"""Admin controls. No remote output, prompt or credential appears in job status."""

import uuid

from fastapi import APIRouter, HTTPException, Query
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.exc import StaleDataError

from streamarr.api.dependencies import CurrentSuperuser, DatabaseSession
from streamarr.api.private_input import PrivateInputRoute
from streamarr.modules.automation.jobs.descriptions import (
    cancel,
    notify_refresh_result,
    queue_descriptions,
)
from streamarr.modules.automation.models.assistant import (
    AssistantSettings,
    DescriptionJob,
)
from streamarr.modules.automation.schemas.assistant import (
    AssistantConfig,
    AssistantTest,
    AssistantWrite,
)
from streamarr.modules.automation.services.assistant import (
    AssistantError,
    connection,
    get_settings,
    prepare,
)
from streamarr.modules.media.models.media import MediaItem

router = APIRouter(route_class=PrivateInputRoute)


def _public(row: AssistantSettings | None) -> dict:
    return {
        "version": row.version if row else 0,
        "config": connection(row).config.model_dump(),
        "has_secret": bool(row and row.credential),
        "defaults": AssistantConfig().model_dump(),
    }


def _error(exc: AssistantError) -> HTTPException:
    return HTTPException(
        409 if exc.code == "settings_changed" else 422, detail=exc.code
    )


@router.get("")
async def assistant_settings(db: DatabaseSession, current_user: CurrentSuperuser):
    return _public(await get_settings(db))


@router.post("/test")
async def test_connection(
    request: AssistantTest, db: DatabaseSession, current_user: CurrentSuperuser
):
    try:
        service = prepare(await get_settings(db), request)
        if request.feature:
            return {
                "sample": await service.test_feature(
                    request.feature, request.sample, request.language
                )
            }
        return {"models": await service.models()}
    except AssistantError as exc:
        raise _error(exc) from None


@router.put("")
async def save_assistant_settings(
    request: AssistantWrite, db: DatabaseSession, current_user: CurrentSuperuser
):
    row = await get_settings(db)
    try:
        previous = connection(row)
        service = prepare(row, request)
        for feature in ("translation", "installation"):
            if getattr(service.config, feature).enabled and previous.signature(
                feature
            ) != service.signature(feature):
                await service.test_feature(feature)
        if row is None:
            row = AssistantSettings(id=1)
            db.add(row)
        row.config = service.config.model_dump()
        row.credential = service.credential
        new_options = service.config.translation
        if new_options != previous.config.translation:
            withdrawn = update(DescriptionJob).where(
                DescriptionJob.state.in_(["queued", "running"])
            )
            if new_options.enabled:
                withdrawn = withdrawn.where(
                    DescriptionJob.language.not_in(new_options.languages)
                )
            await db.execute(
                withdrawn.values(
                    state="cancelled", lease=None, error="translation_unavailable"
                )
            )
        await db.commit()
    except AssistantError as exc:
        raise _error(exc) from None
    except (IntegrityError, StaleDataError):
        await db.rollback()
        raise HTTPException(409, "settings_changed") from None
    return _public(row)


@router.get("/translations")
async def descriptions(
    db: DatabaseSession,
    current_user: CurrentSuperuser,
    item_guid: uuid.UUID | None = None,
    query: str = Query("", max_length=100),
    limit: int = Query(40, ge=1, le=100),
):
    stmt = select(DescriptionJob, MediaItem.title).join(
        MediaItem, MediaItem.guid == DescriptionJob.item_guid
    )
    if item_guid:
        stmt = stmt.where(DescriptionJob.item_guid == item_guid)
    if query.strip():
        stmt = stmt.where(MediaItem.title.icontains(query.strip(), autoescape=True))
    options = connection(await get_settings(db)).config.translation
    rows = await db.execute(
        stmt.order_by(DescriptionJob.due_at.desc(), DescriptionJob.guid).limit(limit)
    )
    return [
        {
            "guid": job.guid,
            "item_guid": job.item_guid,
            "title": title,
            "language": job.language,
            "model": job.model,
            "state": job.state,
            "error": None if job.state == "cancelled" else job.error,
            "regenerable": options.enabled and job.language in options.languages,
            "attempts": job.attempts,
            "prompt_revision": job.prompt_revision,
            "source_revision": job.source_revision,
        }
        for job, title in rows
    ]


@router.post("/translations/{guid}/cancel")
async def cancel_description(
    guid: uuid.UUID, db: DatabaseSession, current_user: CurrentSuperuser
):
    job = await db.scalar(
        select(DescriptionJob).where(DescriptionJob.guid == guid).with_for_update()
    )
    if not job:
        raise HTTPException(404, "job_missing")
    if job.state in {"queued", "running"}:
        item_guid = job.item_guid
        cancel(job, manual=True)
        await db.commit()
        await notify_refresh_result(db, item_guid)
    return {"state": job.state}


@router.post("/translations/{item_guid}/regenerate/{language}")
async def regenerate_description(
    item_guid: uuid.UUID,
    language: str,
    db: DatabaseSession,
    current_user: CurrentSuperuser,
):
    item = await db.get(MediaItem, item_guid)
    if not item:
        raise HTTPException(404, "item_missing")
    if not await queue_descriptions(db, [item], regenerate=language):
        raise HTTPException(409, "translation_unavailable")
    await db.commit()
    return {"state": "queued"}
