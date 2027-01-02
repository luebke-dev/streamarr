"""Installation API Endpoints

This module provides endpoints for initial system setup and installation.
The setup key bootstraps the first administrator. Admin onboarding ends
permanently once that installation is marked complete.
"""

import asyncio
import logging
import os
import shutil
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, EmailStr, Field, field_validator
from redis.exceptions import RedisError
from sqlalchemy import func, select

from streamarr.api.dependencies import DatabaseSession
from streamarr.api.private_input import PrivateInputRoute
from streamarr.modules.auth.security.dependencies import (
    get_current_superuser,
    get_current_user_optional,
    via_link,
)
from streamarr.modules.auth.security.password import validate_password_strength
from streamarr.modules.libraries.models.library import Library
from streamarr.modules.metadata.services.metadata import MetadataService
from streamarr.modules.settings.models.setting import DEFAULT_LOCALE, WIZARD_COMPLETED
from streamarr.modules.settings.services.store import SettingsService
from streamarr.modules.setup.services.installation import InstallationService
from streamarr.modules.setup.services.setup_key import (
    require_setup_key,
    revoke_setup_key,
)
from streamarr.modules.users.models.user import User

router = APIRouter(route_class=PrivateInputRoute)

logger = logging.getLogger(__name__)


class InstallationStatus(BaseModel):
    """Response model for installation status check."""

    installed: bool
    has_users: bool
    site_name: str | None = None


class InstallWizardStep(BaseModel):
    id: str
    label: str
    complete: bool
    required: bool = True
    details: dict = Field(default_factory=dict)


class InstallWizardStatus(BaseModel):
    installed: bool
    current_step: str | None = None
    completed: bool = False
    steps: list[InstallWizardStep]


class InitialSetupRequest(BaseModel):
    """Request model for initial system setup."""

    # Admin user details
    email: EmailStr
    password: str = Field(repr=False)
    first_name: str = Field(..., min_length=1)
    last_name: str = Field(..., min_length=1)

    graphics: dict[str, str] = Field(default_factory=dict, max_length=3)

    # Optional site configuration
    site_name: str | None = Field(default="Streamarr", max_length=100)
    locale: str = DEFAULT_LOCALE

    @field_validator("first_name", "last_name", "site_name", "locale")
    @classmethod
    def validate_text(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("This field must not be blank")
        return value.strip() if value is not None else None

    @field_validator("password")
    @classmethod
    def validate_password(cls, v: str) -> str:
        validate_password_strength(v)
        return v


class InitialSetupResponse(BaseModel):
    """Response model for successful initial setup."""

    success: bool
    message: str
    user_email: str
    site_name: str


def _require_local_setup(request: Request) -> None:
    if via_link(request):
        raise HTTPException(403, "Use your local server address for setup")


async def _require_install_wizard_access(
    db: DatabaseSession,
    request: Request,
    current_user: User | None = Depends(get_current_user_optional),
) -> User | None:
    _require_local_setup(request)
    installation = InstallationService(db)
    if request.method != "GET":
        await installation.lock()
    has_users, closed = await installation.state()
    if not has_users and not closed:
        await require_setup_key(request.headers.get("X-Streamarr-Setup-Key"))
        return None
    if current_user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated"
        )
    admin = await get_current_superuser(current_user, request)
    if closed:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Installation wizard already completed"
        )
    return admin


@router.get("/status", response_model=InstallationStatus)
async def get_installation_status(db: DatabaseSession):
    """
    Check if the system has been installed.

    Returns the installation status, including whether any users exist.
    This endpoint is publicly accessible.
    """
    has_users, closed = await InstallationService(db).state()

    # Get site name if configured
    site_name = None
    if has_users:
        settings_service = SettingsService(db)
        site_name = await settings_service.get("system.site_name", "Streamarr")

    return InstallationStatus(
        installed=has_users or closed,
        has_users=has_users,
        site_name=site_name,
    )


def _installation_checks(admin: bool, graphics: dict) -> dict:
    cache = Path(os.getenv("STREAMARR_ARTWORK_CACHE_DIR", "/cache/artwork")).parent
    free_bytes = shutil.disk_usage(cache if cache.is_dir() else Path("/tmp")).free
    details = {
        "database": True,  # The wizard has already queried PostgreSQL.
        "writable": all(
            os.access(p, os.W_OK | os.X_OK) for p in (cache, "/temp", "/backups")
        ),
        "space_available": free_bytes >= 1024**3,
        "gpu": any(row["accessible"] for row in graphics["devices"]),
        "graphics": graphics,
    }
    if admin:
        details.update(
            free_bytes=free_bytes,
            media_runner=graphics["video_ready"],
        )
    return details


@router.get("/wizard", response_model=InstallWizardStatus)
async def get_install_wizard_status(
    db: DatabaseSession,
    current_user: User | None = Depends(_require_install_wizard_access),
):
    """Return setup checklist state for install/onboarding UIs."""
    # The access check already proved there is no account before setup.
    is_admin = current_user is not None
    user_count = (
        await db.scalar(select(func.count()).select_from(User)) if is_admin else 0
    )
    library_count = await db.scalar(
        select(func.count()).select_from(Library).where(Library.enabled)
    )
    config = await SettingsService(db).get_many(
        [
            "system.site_name",
            "system.locale",
            "system.app_url",
            "network.public_hostname",
        ]
    )
    site_name, locale = config["system.site_name"], config["system.locale"]
    app_url, public_hostname = (
        config["system.app_url"],
        config["network.public_hostname"],
    )
    configured_metadata = []
    if is_admin:
        configured_metadata = [
            provider["name"]
            for provider in await MetadataService(db).list_providers()
            if provider["enabled"] and provider["configured"]
        ]
    steps = [
        InstallWizardStep(
            id="admin_user",
            label="Create administrator",
            complete=is_admin,
            details={"user_count": user_count},
        ),
        InstallWizardStep(
            id="system_settings",
            label="Configure system",
            complete=bool(site_name and locale),
            details={"site_name": site_name, "locale": locale},
        ),
        InstallWizardStep(
            id="libraries",
            label="Enable media libraries",
            complete=bool(library_count),
            required=False,
            details={"library_count": library_count},
        ),
        InstallWizardStep(
            id="network",
            label="Configure public access",
            complete=bool(app_url or public_hostname),
            required=False,
            details={"app_url": app_url, "public_hostname": public_hostname},
        ),
        InstallWizardStep(
            id="metadata",
            label="Configure metadata providers",
            complete=bool(configured_metadata),
            required=False,
            details={"configured_providers": configured_metadata},
        ),
    ]
    from streamarr.modules.setup.services.setup_graphics import setup_inventory

    checks = await asyncio.to_thread(
        _installation_checks,
        is_admin,
        await setup_inventory(db),
    )
    steps.append(
        InstallWizardStep(
            id="system",
            label="Check storage and runtime",
            required=False,
            complete=checks["writable"],
            details=checks,
        )
    )
    incomplete_required = next(
        (step for step in steps if step.required and not step.complete),
        None,
    )
    return InstallWizardStatus(
        installed=is_admin,
        completed=False,
        current_step=incomplete_required.id if incomplete_required else None,
        steps=steps,
    )


@router.post("/setup", response_model=InitialSetupResponse)
async def initial_setup(
    request: Request, db: DatabaseSession, setup_data: InitialSetupRequest
):
    """
    Perform initial system setup.

    This endpoint creates the first admin user and configures basic system settings.
    It can only be called when no users exist in the system.

    **Security Note**: This endpoint is only available before the first user is created.
    After the initial setup, this endpoint will return a 403 Forbidden error.
    """
    _require_local_setup(request)
    installation = InstallationService(db)
    await installation.lock()
    has_users, closed = await installation.state()
    if has_users or closed:
        logger.warning("Installation setup attempted but system is already installed")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="System is already installed. Initial setup cannot be performed again.",
        )

    await require_setup_key(request.headers.get("X-Streamarr-Setup-Key"))

    from streamarr.modules.setup.services.setup_graphics import assignments

    try:
        graphics = (
            await assignments(setup_data.graphics, db) if setup_data.graphics else {}
        )
    except ValueError as exc:
        raise HTTPException(422, detail={"code": "invalid_graphics"}) from exc

    try:
        await installation.perform_initial_setup(
            email=setup_data.email,
            password=setup_data.password,
            first_name=setup_data.first_name,
            last_name=setup_data.last_name,
            site_name=setup_data.site_name,
            locale=setup_data.locale,
            graphics=graphics,
        )

        # Once the account exists the database gate blocks reuse even if Redis is down.
        try:
            await revoke_setup_key()
        except RedisError:
            logger.warning("Setup key cleanup deferred to expiry")

        return InitialSetupResponse(
            success=True,
            message="Initial setup completed successfully",
            user_email=setup_data.email,
            site_name=setup_data.site_name or "Streamarr",
        )

    except Exception as exc:
        await db.rollback()
        logger.error("Initial setup failed (%s)", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to complete initial setup",
        ) from exc


@router.post("/wizard/complete", status_code=status.HTTP_204_NO_CONTENT)
async def complete_install_wizard(
    db: DatabaseSession,
    current_user: User | None = Depends(_require_install_wizard_access),
):
    """Mark the install wizard as completed in system settings."""
    if current_user is None:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Create the administrator account first"
        )
    await SettingsService(db).set(WIZARD_COMPLETED, True)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
