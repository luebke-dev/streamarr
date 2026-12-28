"""Game-runtimes admin API — CRUD for container profiles.

A "game runtime" is a global, admin-controlled :class:`ContainerProfile`: the
Docker image plus the server-side ``runtime_profile`` Coordinator resolves, a
shared container ``env``, and the persistent-state ``state_scope``. Individual
games reference a runtime by name/guid via ``extra_data.coordinator.profile``.

The underlying table is ``container_profile`` — "runtime" is only the
user-facing name in the admin UI. All endpoints require a superuser; runtimes
are a global, security-sensitive resource (they pin the Docker image and env a
game launches with).
"""

import asyncio
import logging
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Literal
from uuid import UUID

import httpx
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field, SecretStr, ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from streamarr.api.dependencies import CurrentSuperuser, DatabaseSession
from streamarr.modules.gaming.models.container_profile import ContainerProfile
from streamarr.modules.gaming.services import container_profiles as profiles
from streamarr.modules.gaming.services import game_firmware, launchers, runner_catalog
from streamarr.modules.gaming.services.coordinator import (
    runner_inventory,
    save_runner_settings,
)
from streamarr.modules.media.models.media import MediaItem, MediaType

logger = logging.getLogger(__name__)

router = APIRouter()

# runtime_profile values Coordinator knows how to resolve (see launch.rs
# build_container_config). "gow-app" is the generic, GOW-agnostic launcher.
ALLOWED_RUNTIME_PROFILES = {"none", "gow-app"}
# Persistent-state scope for the /home/retro mount (see ContainerProfile).
ALLOWED_STATE_SCOPES = {"game", "user"}


# ── Request / Response schemas ──────────────────────────────────────────────


class RuntimeResponse(BaseModel):
    guid: UUID
    launcher: str | None = None
    launcher_title: str | None = None
    enabled: bool
    available: bool
    manifest: dict[str, Any]
    runner_guid: UUID | None = None
    name: str
    kind: str
    docker_image: str
    runtime_profile: str
    state_scope: str
    env: dict[str, str] = {}
    is_builtin: bool
    created_at: datetime | None = None
    updated_at: datetime | None = None


class RunnerCapabilities(BaseModel, extra="forbid"):
    platforms: list[str] | None = Field(default=None, max_length=128)
    save_folders: list[str] | None = Field(default=None, max_length=8)


class RuntimeCreateRequest(RunnerCapabilities):
    name: str = Field(min_length=1, max_length=64)
    kind: str = Field(min_length=1, max_length=32)
    docker_image: str = Field(min_length=1, max_length=255)
    runtime_profile: str = "gow-app"
    state_scope: str = "game"
    env: dict[str, str] = {}


class RuntimeUpdateRequest(RunnerCapabilities):
    enabled: bool | None = None
    runner_guid: UUID | None = None
    name: str | None = Field(default=None, min_length=1, max_length=64)
    kind: str | None = Field(default=None, min_length=1, max_length=32)
    docker_image: str | None = Field(default=None, min_length=1, max_length=255)
    runtime_profile: str | None = None
    state_scope: str | None = None
    env: dict[str, str] | None = None


def _capabilities(body: RunnerCapabilities, scope: str, profile=None) -> dict:
    fields = {}
    if (
        profile
        and profile.is_builtin
        and {"platforms", "save_folders"} & body.model_fields_set
    ):
        raise HTTPException(
            422, "Clone a built-in runner to customize its capabilities."
        )
    try:
        if body.platforms is not None:
            fields["platforms"] = runner_catalog.validate_platforms(body.platforms)
        if body.save_folders is not None:
            fields["save_folders"] = runner_catalog.validate_save_folders(
                body.save_folders
            )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if scope != "game" and fields.get(
        "save_folders", getattr(profile, "save_folders", None)
    ):
        raise HTTPException(422, "Save folders require isolated per-game storage.")
    return fields


def _serialize(profile: Any) -> RuntimeResponse:
    return RuntimeResponse(
        guid=profile.guid,
        launcher=profile.launcher,
        launcher_title=launchers.BY_KEY[profile.launcher].title
        if profile.launcher in launchers.BY_KEY
        else None,
        enabled=profile.enabled,
        available=profile.available,
        manifest=profiles.metadata(profile) if not profile.launcher else {},
        runner_guid=profile.runner_guid,
        name=profile.name,
        kind=profile.kind,
        docker_image=profiles.effective_image(profile),
        runtime_profile=profile.runtime_profile,
        state_scope=getattr(profile, "state_scope", "game") or "game",
        env=dict(profile.env or {}),
        is_builtin=profile.is_builtin,
        created_at=profile.created_at,
        updated_at=profile.updated_at,
    )


def _validate_docker_image(value: str) -> str:
    """Require a non-empty image when saving a profile."""
    image = str(value).strip()
    if not image:
        raise HTTPException(status_code=400, detail="Docker image is required")
    if not profiles.valid_image_reference(image):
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
    preview_encoders: int = Field(default=2, ge=0, le=4, strict=True)
    preview_hardware_only: bool = Field(default=False, strict=True)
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
async def audit_games(
    db: DatabaseSession, _admin: CurrentSuperuser, verify: bool = False
):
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
    ref = MediaItem.extra_data["coordinator"]["profile"].as_string()
    rows = await db.execute(
        select(MediaItem.guid, MediaItem.title, ref)
        .where(
            MediaItem.media_type == MediaType.GAMES,
            MediaItem.guid.in_(guids) | ref.is_not(None),
        )
        .order_by(MediaItem.title)
    )
    for guid, title, name in rows:
        profile = by_ref.get(name)
        key = profiles.compute_app_id(
            user_guid="inventory",
            game_guid=str(guid),
            state_scope=profile.state_scope if profile else "game",
            profile_name=profile.name if profile else None,
        ).removeprefix("inventory-")
        if key in bindings:
            bindings[key].games.append(RunnerGame(guid=guid, title=title or str(guid)))
    return result


def validated_env(env: dict[str, str]) -> dict[str, str]:
    if any(
        key.startswith((*launchers.RESERVED_ENV, "STREAMARR_STORE_")) for key in env
    ):
        raise HTTPException(422, "Reserved runner environment variable")
    try:
        profiles.validate_settings(env)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return env


@router.put(
    "/settings", response_model=RunnerSettings, response_model_exclude_none=True
)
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


@router.get("/firmware")
async def firmware_status(_admin: CurrentSuperuser):
    """Report known system slots. Never return file contents or host paths."""
    try:
        return await asyncio.to_thread(
            game_firmware.inventory,
            Path(profiles.GAMES_LIBRARY_CONTAINER),
            profiles.GAMES_BIOS_SUBDIR,
        )
    except (OSError, RuntimeError) as exc:
        raise HTTPException(503, "Games storage unavailable.") from exc


@router.put("/firmware/{platform}", status_code=204)
async def upload_firmware(
    platform: str, path: str, request: Request, _admin: CurrentSuperuser
):
    """Write a predefined file, with explicit confirmation for replacements."""
    if request.headers.get("content-type") != "application/octet-stream":
        raise HTTPException(415, "Send a single binary system file.")
    try:
        await game_firmware.install(
            Path(profiles.GAMES_LIBRARY_CONTAINER),
            profiles.GAMES_BIOS_SUBDIR,
            platform,
            path,
            request.stream(),
            request.headers.get("if-match"),
        )
    except game_firmware.FirmwareConflict as exc:
        revision = exc.args[0] if exc.args else None
        raise HTTPException(
            409, {"code": "confirm_replacement", "revision": revision}
        ) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except (OSError, RuntimeError) as exc:
        raise HTTPException(503, "Cannot write to the system directory.") from exc


@router.get("/launcher-presets")
async def launcher_presets(_admin: CurrentSuperuser):
    """Store recipes supported by the installed version, including their required runner."""
    return [launcher.preset() for launcher in launchers.LAUNCHERS]


@asynccontextmanager
async def _publishing(db):
    try:
        yield
    except IntegrityError as exc:
        await db.rollback()
        error = str(exc.orig)
        if "uq_profile_launcher" in error or "container_profile.launcher" in error:
            raise HTTPException(409, "This launcher already has a profile") from exc
        if "uq_container_profile_name" in error or "container_profile.name" in error:
            raise HTTPException(
                409, "This game profile name is already in use"
            ) from exc
        raise


@router.get("", response_model=list[RuntimeResponse])
async def list_runtimes(db: DatabaseSession, _admin: CurrentSuperuser):
    """List all game runtimes (container profiles), ordered by name."""
    items = await profiles.list_profiles(db)
    # Retired store profiles can still own installations. Only expose bindings
    # supported by the current catalog, without repurposing their state.
    return [
        _serialize(p) for p in items if not p.launcher or p.launcher in launchers.BY_KEY
    ]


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

    if not name or not body.kind.strip() or body.kind.strip() == "launcher":
        raise HTTPException(
            422, "Create a runner here. Enable launchers in the Games library."
        )
    async with _publishing(db):
        profile = await profiles.create(
            db,
            name=name,
            kind=body.kind.strip(),
            docker_image=docker_image,
            runtime_profile=runtime_profile,
            env=validated_env(body.env),
            state_scope=state_scope,
            **_capabilities(body, state_scope),
        )
    return _serialize(profile)


@router.get("/{guid}", response_model=RuntimeResponse)
async def get_runtime(guid: UUID, db: DatabaseSession, _admin: CurrentSuperuser):
    """Fetch a single game runtime by guid."""
    profile = await profiles.get_by_guid(db, guid)
    if profile is None:
        raise HTTPException(status_code=404, detail="Runtime not found")
    return _serialize(profile)


async def _require_unused_runner(db, guid):
    used = await db.scalar(
        select(ContainerProfile.guid)
        .where(ContainerProfile.runner_guid == guid)
        .limit(1)
    )
    if used:
        raise HTTPException(409, "Reassign the launchers using this runner first.")


async def _edit_binding(db, profile: ContainerProfile, body: RuntimeUpdateRequest):
    if body.model_fields_set - {"runner_guid", "env"}:
        raise HTTPException(
            422, "A launcher inherits its image and runtime from its runner."
        )
    fields: dict[str, Any] = {}
    if "runner_guid" in body.model_fields_set:
        runner = (
            await profiles.get_by_guid(db, body.runner_guid)
            if body.runner_guid
            else None
        )
        store = launchers.BY_KEY.get(profile.launcher or "")
        if (
            not store
            or not runner
            or runner.launcher
            or runner.kind != store.runner
            or runner.runtime_profile != "gow-app"
        ):
            raise HTTPException(422, "Select a compatible runner for the launcher.")
        fields["runner"] = runner
    if body.env is not None:
        fields["env"] = validated_env(body.env)
    return _serialize(await profiles.update(db, profile, **fields))


async def _runner_changes(db, profile, body: RuntimeUpdateRequest) -> dict[str, Any]:
    fields = _capabilities(body, body.state_scope or profile.state_scope, profile)
    if body.enabled is not None:
        fields["enabled"] = body.enabled
    if body.name is not None:
        name = body.name.strip()
        if not name:
            raise HTTPException(422, "Choose a runner name")
        if name != profile.name:
            # Builtin names are also used for default runner resolution.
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
        if not body.kind.strip() or body.kind.strip() == "launcher":
            raise HTTPException(422, "Choose a runner type.")
        fields["kind"] = body.kind.strip()
    if body.docker_image is not None:
        image = _validate_docker_image(body.docker_image)
        # Saving unrelated settings must not freeze the builtin on today's digest.
        if image != profiles.effective_image(profile):
            fields["docker_image"] = image
    if body.runtime_profile is not None:
        fields["runtime_profile"] = _validate_runtime_profile(body.runtime_profile)
    if body.state_scope is not None:
        if profile.is_builtin and body.state_scope != profile.state_scope:
            raise HTTPException(409, "Built-in storage scope is fixed.")
        fields["state_scope"] = _validate_state_scope(body.state_scope)
    if body.env is not None:
        fields["env"] = validated_env(body.env)
    return fields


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

    if profile.runner_guid:
        return await _edit_binding(db, profile, body)
    if "runner_guid" in body.model_fields_set:
        raise HTTPException(422, "Only a launcher can select a runner.")
    fields = await _runner_changes(db, profile, body)
    if any(
        field in fields and fields[field] != getattr(profile, field)
        for field in ("kind", "runtime_profile")
    ):
        if profile.is_builtin:
            raise HTTPException(
                409, "The type and protocol of a built-in runner are fixed."
            )
        await _require_unused_runner(db, profile.guid)

    if (
        "name" in fields
        or fields.get("state_scope", profile.state_scope) != profile.state_scope
    ) and await profiles.referenced_games(db, profile):
        raise HTTPException(
            409, "Runner in use. Clone it before changing its name or storage scope."
        )
    async with _publishing(db):
        updated = await profiles.update(db, profile, **fields)
    return _serialize(updated)


@router.delete("/{guid}", status_code=204)
async def delete_runtime(guid: UUID, db: DatabaseSession, _admin: CurrentSuperuser):
    """Delete a game runtime. Builtin runtimes cannot be deleted."""
    profile = await profiles.get_by_guid(db, guid)
    if profile is None:
        raise HTTPException(status_code=404, detail="Runtime not found")
    if profile.launcher:
        raise HTTPException(409, "Disable this launcher in the Games library.")
    await _require_unused_runner(db, profile.guid)
    if await profiles.referenced_games(db, profile):
        raise HTTPException(409, "Runner in use. Reassign its games first.")
    try:
        await profiles.delete(db, profile)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
