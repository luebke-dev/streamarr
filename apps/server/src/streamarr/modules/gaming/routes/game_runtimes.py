"""Game-runtimes admin API — CRUD for container profiles.

A "game runtime" is a global, admin-controlled :class:`ContainerProfile`: the
Docker image plus the server-side ``runtime_profile`` Lightrays resolves, a
shared container ``env``, and the persistent-state ``state_scope``. Individual
games reference a runtime by name/guid via ``extra_data.lightrays.profile``.

The underlying table is ``container_profile`` — "runtime" is only the
user-facing name in the admin UI. All endpoints require a superuser; runtimes
are a global, security-sensitive resource (they pin the Docker image and env a
game launches with).
"""

import logging
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

import httpx
from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field, SecretStr, ValidationError
from sqlalchemy import select

from streamarr.api.dependencies import CurrentSuperuser, DatabaseSession
from streamarr.modules.gaming.services import container_profiles as profiles
from streamarr.modules.gaming.services.lightrays import (
    runner_inventory,
    save_runner_settings,
)
from streamarr.modules.media.models.media import MediaItem, MediaType

logger = logging.getLogger(__name__)

router = APIRouter()

# runtime_profile values Lightrays knows how to resolve (see launch.rs
# build_container_config). "gow-app" is the generic, GOW-agnostic launcher.
ALLOWED_RUNTIME_PROFILES = {"none", "gow-steam", "gow-app"}
# Persistent-state scope for the /home/retro mount (see ContainerProfile).
ALLOWED_STATE_SCOPES = {"game", "user"}


# ── Request / Response schemas ──────────────────────────────────────────────


class RuntimeResponse(BaseModel):
    guid: UUID
    name: str
    kind: str
    docker_image: str
    runtime_profile: str
    state_scope: str
    env: dict[str, str] = {}
    is_builtin: bool
    created_at: datetime | None = None
    updated_at: datetime | None = None


class RuntimeCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    kind: str = Field(min_length=1, max_length=32)
    docker_image: str = Field(min_length=1, max_length=255)
    runtime_profile: str = "gow-app"
    state_scope: str = "game"
    env: dict[str, str] = {}


class RuntimeUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=64)
    kind: str | None = Field(default=None, min_length=1, max_length=32)
    docker_image: str | None = Field(default=None, min_length=1, max_length=255)
    runtime_profile: str | None = None
    state_scope: str | None = None
    env: dict[str, str] | None = None


def _serialize(profile: Any) -> RuntimeResponse:
    return RuntimeResponse(
        guid=profile.guid,
        name=profile.name,
        kind=profile.kind,
        docker_image=profile.docker_image,
        runtime_profile=profile.runtime_profile,
        state_scope=getattr(profile, "state_scope", "game") or "game",
        env=dict(profile.env or {}),
        is_builtin=profile.is_builtin,
        created_at=profile.created_at,
        updated_at=profile.updated_at,
    )


def _validate_docker_image(value: str) -> str:
    """Validate a Docker image reference (mirrors the launch-time check)."""
    image = str(value).strip()
    if not image:
        raise HTTPException(status_code=400, detail="Docker image is required")
    allowed = set("._-/:@")
    if (
        len(image) > 255
        or image.startswith(("-", "/", ":"))
        or image.endswith("/")
        or "//" in image
        or ".." in image
        or not all(ch.isascii() and (ch.isalnum() or ch in allowed) for ch in image)
    ):
        raise HTTPException(status_code=400, detail="Invalid Docker image reference")
    return image


def _validate_runtime_profile(value: str) -> str:
    rp = str(value).strip()
    if rp not in ALLOWED_RUNTIME_PROFILES:
        raise HTTPException(
            status_code=400,
            detail=f"runtime_profile must be one of {sorted(ALLOWED_RUNTIME_PROFILES)}",
        )
    return rp


def _validate_state_scope(value: str) -> str:
    scope = str(value).strip()
    if scope not in ALLOWED_STATE_SCOPES:
        raise HTTPException(
            status_code=400,
            detail=f"state_scope must be one of {sorted(ALLOWED_STATE_SCOPES)}",
        )
    return scope


# ── Endpoints ───────────────────────────────────────────────────────────────


class RunnerGame(BaseModel):
    guid: UUID
    title: str


class Binding(BaseModel):
    key: str
    group: str
    image: str
    mount_count: int
    read_only: int
    games: list[RunnerGame] = Field(default_factory=list)


class RunnerDefaults(BaseModel):
    revision: int = Field(ge=0)
    stun_server: str = Field(max_length=320)
    turn_server: str = Field(max_length=320)
    turn_username: str = Field(max_length=256)
    max_sessions_global: int = Field(ge=0, le=65535)
    max_sessions_per_user: int = Field(ge=0, le=65535)
    session_timeout_secs: int = Field(ge=0, le=86400)
    reconnect_grace_secs: int = Field(ge=0, le=3600)
    twitch_grace_secs: int = Field(ge=0, le=3600)
    ws_ticket_ttl_secs: int = Field(ge=10, le=600)
    gow_image: str = Field(min_length=1, max_length=255)
    gow_compositor: Literal["sway", "gamescope"]
    # Older runners reject unknown settings. Only forward this preference
    # when the runner advertised it and the admin included it in the form.
    prefer_vulkan: bool | None = Field(default=None, strict=True)
    hostname: str | None = Field(default=None, min_length=1, max_length=80)
    dump_container_logs: bool | None = Field(default=None, strict=True)


class RunnerSettings(RunnerDefaults):
    """Public projection of the runner's settings, including legacy environment defaults."""

    turn_password_set: bool


class RunnerUpdate(RunnerDefaults, extra="forbid"):
    turn_password: SecretStr = SecretStr("")


class Inventory(BaseModel):
    runtime: str
    runtime_available: bool | None = None
    compositor: str
    vulkan_encoders: list[str] = Field(default_factory=list)
    memory_mb: int | None
    cpu_millis: int | None
    max_sessions: int
    per_user: int
    grace_seconds: int
    settings: RunnerSettings | None = None
    apps: list[Binding]


@router.get("/audit")
async def latest_game_audit(_admin: CurrentSuperuser):
    from streamarr.modules.gaming.services.game_audit import last_inspection

    return await last_inspection()


@router.post("/audit")
async def audit_games(db: DatabaseSession, _admin: CurrentSuperuser, verify: bool = False):
    from streamarr.modules.gaming.services.game_audit import (
        InspectionBusy,
        run_inspection,
    )

    try:
        return await run_inspection(db, verify)
    except InspectionBusy as exc:
        raise HTTPException(409, "Game inspection already running") from exc


@router.get("/inventory", response_model=Inventory)
async def inventory(
    db: DatabaseSession,
    admin: CurrentSuperuser,
    response: Response,
    host: str = "default",
):
    """Match private state keys without copying host paths into shared profiles."""
    response.headers["Cache-Control"] = "private, no-store"
    try:
        result = Inventory.model_validate(await runner_inventory(str(admin.guid), host))
    except (httpx.HTTPError, RuntimeError, ValidationError, ValueError) as exc:
        raise HTTPException(503, "Runner inventory unavailable") from exc
    if not result.apps:
        return result
    bindings = {a.key: a for a in result.apps}
    for app in result.apps:
        app.games = []
    by_ref = profiles.by_reference(await profiles.list_profiles(db))
    guids = []
    for key in bindings:
        try:
            guids.append(UUID(key))
        except ValueError:
            continue
    ref = MediaItem.extra_data["lightrays"]["profile"].as_string()
    rows = await db.execute(select(MediaItem.guid, MediaItem.title, ref).where(
        MediaItem.media_type == MediaType.GAMES,
        MediaItem.guid.in_(guids) | ref.is_not(None),
    ).order_by(MediaItem.title))
    for guid, title, name in rows:
        profile = by_ref.get(name)
        key = profiles.compute_app_id(
            user_guid="inventory", game_guid=str(guid),
            state_scope=profile.state_scope if profile else "game",
            profile_name=profile.name if profile else None,
        ).removeprefix("inventory-")
        if key in bindings:
            bindings[key].games.append(RunnerGame(guid=guid, title=title or str(guid)))
    return result


def validated_env(env: dict[str, str]) -> dict[str, str]:
    try:
        profiles.runner_limits(env)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return env


@router.put("/settings", response_model=RunnerSettings, response_model_exclude_none=True)
async def configure_runner(
    body: RunnerUpdate,
    admin: CurrentSuperuser,
    response: Response,
    host: str = "default",
):
    """Apply one versioned update on the runner. Never return the TURN password."""
    response.headers["Cache-Control"] = "private, no-store"
    payload = body.model_dump(exclude={"turn_password"}, exclude_none=True)
    payload["turn_password"] = body.turn_password.get_secret_value()
    try:
        return RunnerSettings.model_validate(
            await save_runner_settings(str(admin.guid), payload, host)
        )
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 409:
            raise HTTPException(
                409, "Runner settings have changed. Reload first."
            ) from None
        if exc.response.status_code == 422:
            raise HTTPException(422, "Invalid runner settings") from None
    except (httpx.HTTPError, RuntimeError, ValueError):
        pass
    raise HTTPException(503, "Runner settings unavailable")


@router.get("", response_model=list[RuntimeResponse])
async def list_runtimes(db: DatabaseSession, _admin: CurrentSuperuser):
    """List all game runtimes (container profiles), ordered by name."""
    items = await profiles.list_profiles(db)
    return [_serialize(p) for p in items]


@router.post("", response_model=RuntimeResponse, status_code=201)
async def create_runtime(
    body: RuntimeCreateRequest, db: DatabaseSession, _admin: CurrentSuperuser
):
    """Create a new game runtime."""
    name = body.name.strip()
    if await profiles.get_by_name(db, name):
        raise HTTPException(
            status_code=409, detail=f"A runtime named '{name}' already exists"
        )
    docker_image = _validate_docker_image(body.docker_image)
    runtime_profile = _validate_runtime_profile(body.runtime_profile)
    state_scope = _validate_state_scope(body.state_scope)

    profile = await profiles.create(
        db,
        name=name,
        kind=body.kind.strip(),
        docker_image=docker_image,
        runtime_profile=runtime_profile,
        env=validated_env(body.env),
        state_scope=state_scope,
    )
    return _serialize(profile)


@router.get("/{guid}", response_model=RuntimeResponse)
async def get_runtime(guid: UUID, db: DatabaseSession, _admin: CurrentSuperuser):
    """Fetch a single game runtime by guid."""
    profile = await profiles.get_by_guid(db, guid)
    if profile is None:
        raise HTTPException(status_code=404, detail="Runtime not found")
    return _serialize(profile)


@router.put("/{guid}", response_model=RuntimeResponse)
async def update_runtime(
    guid: UUID,
    body: RuntimeUpdateRequest,
    db: DatabaseSession,
    _admin: CurrentSuperuser,
):
    """Update a game runtime. Builtins are editable but cannot be renamed."""
    profile = await profiles.get_by_guid(db, guid)
    if profile is None:
        raise HTTPException(status_code=404, detail="Runtime not found")

    fields: dict[str, Any] = {}
    if body.name is not None:
        name = body.name.strip()
        if name != profile.name:
            # Renaming a builtin would break the default-runtime fallback
            # (resolve_launch_config looks the "steam" builtin up by name).
            if profile.is_builtin:
                raise HTTPException(
                    status_code=400, detail="Builtin runtimes cannot be renamed"
                )
            existing = await profiles.get_by_name(db, name)
            if existing and existing.guid != profile.guid:
                raise HTTPException(
                    status_code=409,
                    detail=f"A runtime named '{name}' already exists",
                )
            fields["name"] = name
    if body.kind is not None:
        fields["kind"] = body.kind.strip()
    if body.docker_image is not None:
        fields["docker_image"] = _validate_docker_image(body.docker_image)
    if body.runtime_profile is not None:
        fields["runtime_profile"] = _validate_runtime_profile(body.runtime_profile)
    if body.state_scope is not None:
        fields["state_scope"] = _validate_state_scope(body.state_scope)
    if body.env is not None:
        fields["env"] = validated_env(body.env)

    if ("name" in fields or fields.get("state_scope", profile.state_scope) != profile.state_scope) and await profiles.referenced_games(db, profile):
        raise HTTPException(409, "Runner in use. Clone it before changing its name or storage scope.")
    updated = await profiles.update(db, profile, **fields)
    return _serialize(updated)


@router.delete("/{guid}", status_code=204)
async def delete_runtime(guid: UUID, db: DatabaseSession, _admin: CurrentSuperuser):
    """Delete a game runtime. Builtin runtimes cannot be deleted."""
    profile = await profiles.get_by_guid(db, guid)
    if profile is None:
        raise HTTPException(status_code=404, detail="Runtime not found")
    if await profiles.referenced_games(db, profile):
        raise HTTPException(409, "Runner in use. Reassign its games first.")
    try:
        await profiles.delete(db, profile)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
