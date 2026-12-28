"""Private installation management and minimal player status on the game page."""

import logging
from typing import Literal
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import StrictBool, ValidationError
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.exc import StaleDataError

from streamarr.api.dependencies import (
    CurrentSuperuser,
    CurrentUser,
    DatabaseSession,
    UserPermissionsDep,
)
from streamarr.api.private_input import PrivateInputRoute
from streamarr.api.rate_limit import rate_limit
from streamarr.infrastructure.messaging.broker import worker_task
from streamarr.modules.automation.services.assistant import AssistantError
from streamarr.modules.computing.services.runners import Unavailable
from streamarr.modules.gaming.services.installs import (
    access,
    advice,
    automatic,
    manager,
    sessions,
    views,
)
from streamarr.modules.gaming.services.installs.contracts import (
    Operation,
    Registration,
    Version,
)
from streamarr.modules.gaming.services.installs.storage import InstallError

logger = logging.getLogger(__name__)


class InstallRoute(PrivateInputRoute):
    validation_message = "invalid_plan"

    def get_route_handler(self):
        handler = super().get_route_handler()

        async def route(request):
            try:
                response = await handler(request)
            except InstallError as exc:
                raise HTTPException(409, str(exc)) from None
            except AssistantError as exc:
                raise HTTPException(409, "assistant_" + exc.code) from None
            except (StaleDataError, IntegrityError):
                raise HTTPException(409, "conflicting_build") from None
            except ValidationError:
                raise HTTPException(422, "invalid_plan") from None
            except (httpx.HTTPError, Unavailable):
                raise HTTPException(503, "host_unavailable") from None
            except OSError:
                raise HTTPException(409, "storage_error") from None
            response.headers["Cache-Control"] = "private, no-store"
            return response

        return route


class SetupPolicy(Version):
    enabled: StrictBool


router = APIRouter(route_class=InstallRoute)
limit = rate_limit(max_calls=40, window_seconds=60, scope="installation_operations")


async def _wake(job):
    if job.due_at is not None:
        try:
            await worker_task("advance_installation").kiq(str(job.guid))
        except Exception:
            logger.warning(
                "Installation %s will be picked up by scheduled recovery", job.guid
            )


@router.post("/games/{game}/reset-mods", dependencies=[Depends(limit)], status_code=204)
async def reset_private_mods(
    game: UUID,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
    db: DatabaseSession,
):
    item = await views.visible_game(db, game, current_user, permissions)
    await access.reset_mods(db, item, current_user, permissions)


@router.get("")
async def list_installations(
    current_user: CurrentSuperuser,
    db: DatabaseSession,
    game: UUID | None = None,
    active: bool = True,
    offset: int = Query(0, ge=0),
    limit: int = Query(30, ge=1, le=100),
):
    return await views.list_jobs(
        db, game=game, active=active, offset=offset, limit=limit
    )


@router.get("/options")
async def installation_options(current_user: CurrentSuperuser, db: DatabaseSession):
    return await views.options(db)


@router.post("", dependencies=[Depends(limit)])
async def register_package(
    body: Registration, current_user: CurrentSuperuser, db: DatabaseSession
):
    job = await manager.register(db, body, current_user.guid)
    return views.summary(job)


@router.get("/{guid}")
async def get_installation(
    guid: UUID, current_user: CurrentSuperuser, db: DatabaseSession
):
    return await views.detail(db, await views.find(db, guid), current_user.guid)


@router.get("/{guid}/files")
async def list_files(
    guid: UUID,
    current_user: CurrentSuperuser,
    db: DatabaseSession,
    section: Literal["package", "output"] = "package",
    search: str = Query("", max_length=512),
    offset: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
):
    job = await views.find(db, guid)
    rows = views.files(job, section)
    if search:
        text = search.casefold()
        rows = [r for r in rows if text in r["path"].casefold()]
    return {
        "items": [
            {k: v for k, v in row.items() if k != "modified"}
            for row in rows[offset : offset + limit]
        ],
        "total": len(rows),
        "attempt": job.attempt,
    }


@router.post("/{guid}/actions", dependencies=[Depends(limit)])
async def change_installation(
    guid: UUID, body: Operation, current_user: CurrentSuperuser, db: DatabaseSession
):
    job = await manager.change(db, guid, body, current_user.guid)
    summary = views.summary(job)
    await _wake(job)
    return summary


async def _same_attempt(db, guid, body: Version):
    job = await views.find(db, guid, lock=True)
    if job.version != body.version or job.attempt != body.attempt:
        raise InstallError("phase_changed")
    return job


@router.post(
    "/{guid}/suggest",
    dependencies=[
        Depends(
            rate_limit(max_calls=5, window_seconds=60, scope="installation_suggestions")
        )
    ],
)
async def suggest_profile(
    guid: UUID, body: Version, current_user: CurrentSuperuser, db: DatabaseSession
):
    return await advice.suggest(db, guid, body, current_user.guid)


@router.put("/{guid}/automatic", dependencies=[Depends(limit)], status_code=204)
async def auto_setup(
    guid: UUID, body: SetupPolicy, current_user: CurrentSuperuser, db: DatabaseSession
):
    job = await _same_attempt(db, guid, body)
    await automatic.set_rule(db, job, current_user.guid, body.enabled)


@router.post("/{guid}/session", dependencies=[Depends(limit)])
async def join_setup(
    guid: UUID,
    body: Version,
    request: Request,
    current_user: CurrentSuperuser,
    db: DatabaseSession,
):
    job = await _same_attempt(db, guid, body)
    manager.require(job, "manual", "testing")
    if job.plan.get("automatic"):
        raise InstallError("takeover_required")
    return await sessions.ticket(
        job,
        current_user.guid,
        via_link=request.headers.get("x-streamarr-remote") == "1",
    )


@router.get("/{guid}/screen", dependencies=[Depends(limit)])
async def review_screen(
    guid: UUID, current_user: CurrentSuperuser, db: DatabaseSession
):
    job = await views.find(db, guid, lock=True)
    frame = await views.review_image(db, job, current_user.guid)
    return Response(content=frame, media_type="image/jpeg")
