"""Admin-only management of the same runners used for games and media."""

import asyncio
import uuid

from fastapi import APIRouter, HTTPException, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import BaseModel
from sqlalchemy import select, text
from sqlmodel import col

from streamarr.api.dependencies import CurrentSuperuser, DatabaseSession
from streamarr.modules.computing.services import runners
from streamarr.modules.settings.models.setting import Setting
from streamarr.modules.settings.services.store import SettingsService


class _PrivateRunnerRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def route(request):
            try:
                return await handler(request)
            except RequestValidationError:
                # Validation errors for a missing field normally echo the whole
                # registration body, including a sibling signing credential.
                raise HTTPException(422, "Invalid runner settings") from None

        return route


router = APIRouter(route_class=_PrivateRunnerRoute)


class ComputingStatus(BaseModel):
    provider: str
    detected: bool


class HostInfo(runners.Policy):
    capabilities: runners.Capabilities | None
    url: str
    builtin: bool


def _info(row, sample):
    node = runners.host(row)
    return HostInfo(
        **node.policy.model_dump(),
        url=node.url,
        builtin=node.id == runners.PRIMARY,
        capabilities=sample,
    )


async def _snapshot(rows):
    results = await asyncio.gather(*(runners.host(r).sample(fresh=True) for r in rows))
    return [_info(row, caps) for row, caps in zip(rows, results, strict=True)]


async def _for_update(db):
    # The first save on existing installations has no row to lock yet.
    if db.get_bind().dialect.name == "postgresql":
        await db.execute(text("SELECT pg_advisory_xact_lock(734008911)"))
    # Re-read after concurrent admin changes instead of updating a cached list.
    value = await db.scalar(
        select(Setting.value)
        .where(col(Setting.key) == runners.STORAGE_KEY)
        .with_for_update()
    )
    return (
        [runners.Stored.model_validate(v) for v in value]
        if value
        else await runners.registry(db)
    )


async def _save(db, rows):
    await SettingsService(db).set(
        runners.STORAGE_KEY, [r.model_dump(exclude_none=True) for r in rows]
    )


@router.get("/status", response_model=ComputingStatus)
async def get_computing_status(current_user: CurrentSuperuser, db: DatabaseSession):
    """Report the actual execution provider, not the environment of the API."""
    return ComputingStatus(
        provider="coordinator", detected=bool(await runners.candidates("video", db))
    )


@router.get("/hosts", response_model=list[HostInfo])
async def list_hosts(
    current_user: CurrentSuperuser, db: DatabaseSession, response: Response
):
    response.headers["Cache-Control"] = "private, no-store"
    return await _snapshot(await runners.registry(db))


@router.post("/hosts", response_model=HostInfo, status_code=201)
async def register_host(
    body: runners.Registration, current_user: CurrentSuperuser, db: DatabaseSession
):
    """Pair only after an authenticated capability response. Never send the shared secret."""
    ident = uuid.uuid4().hex
    secret = body.secret.get_secret_value()
    if (
        not 32 <= len(secret) <= 1024
        or secret.strip() != secret
        or len(set(body.roles)) != len(body.roles)
    ):
        raise HTTPException(422, "Invalid runner settings")
    row = runners.Stored(
        id=ident,
        name=body.name,
        url=body.url,
        roles=body.roles,
        sealed=runners.seal(ident, body.url, secret),
    )
    caps = await runners.host(row).sample(fresh=True)
    if caps is None:
        raise HTTPException(
            422, "Could not verify Coordinator. Check the URL, version and signing key."
        )
    rows = await _for_update(db)
    if len(rows) >= 16:
        raise HTTPException(409, "Up to 16 runners are supported")
    if any(runners.host(r).url == body.url for r in rows):
        raise HTTPException(409, "Runner already exists")
    rows.append(row)
    await _save(db, rows)
    return _info(row, caps)


@router.put("/hosts/{ident}", response_model=HostInfo)
async def update_host(
    ident: str,
    body: runners.Policy,
    current_user: CurrentSuperuser,
    db: DatabaseSession,
):
    if ident != body.id:
        raise HTTPException(422, "Runner ID does not match")
    rows = await _for_update(db)
    row = next((r for r in rows if r.id == ident), None)
    if not row:
        raise HTTPException(404, "Unknown runner")
    if row.revision != body.revision:
        raise HTTPException(409, "Reload the runner settings")
    updated = runners.Stored(**body.model_dump(), url=row.url, sealed=row.sealed)
    updated.revision += 1
    caps = await runners.host(row).sample(fresh=True)
    if not caps and not set(updated.roles).issubset(row.roles):
        raise HTTPException(409, "Cannot enable new roles on an offline host")
    if any(
        getattr(updated, key) and not getattr(row, key)
        for key in ("steam_apparmor", "proton_apparmor")
    ) and (
        "gaming" not in updated.roles
        or not caps
        or "gaming" not in caps.roles
        or caps.runtime != "docker"
        or not caps.valve_apparmor
    ):
        raise HTTPException(
            409, "The host must enable the Valve AppArmor profile first."
        )
    for role, key in (("gaming", updated.gaming_gpu), ("video", updated.video_gpu)):
        if key in ("auto", "cpu") or key == getattr(row, role + "_gpu"):
            continue
        if not caps or not any(g.id == key and role in g.roles for g in caps.devices):
            raise HTTPException(422, "Incompatible or unavailable GPU")
    rows[rows.index(row)] = updated
    await _save(db, rows)
    return _info(updated, caps)


@router.delete("/hosts/{ident}", status_code=204)
async def remove_host(ident: str, current_user: CurrentSuperuser, db: DatabaseSession):
    if ident == runners.PRIMARY:
        raise HTTPException(409, "The bundled runner cannot be removed")
    rows = await _for_update(db)
    row = next((r for r in rows if r.id == ident), None)
    if row is None:
        raise HTTPException(404, "Unknown runner")
    caps = await runners.host(row).sample(fresh=True)
    if row.roles or (caps and (caps.transcodes or caps.games or caps.analysis)):
        raise HTTPException(409, "Disable all roles and let active jobs finish first")
    rows.remove(row)
    await _save(db, rows)
