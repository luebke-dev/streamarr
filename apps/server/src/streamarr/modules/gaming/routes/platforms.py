"""Platform API endpoints."""

from fastapi import APIRouter, Response

from streamarr.api.dependencies import CurrentUser, DatabaseSession, UserPermissionsDep
from streamarr.modules.gaming.services.game_offerings import offered_platforms
from streamarr.modules.gaming.services.game_platforms import (
    normalize_platform,
    platform_spec,
)
from streamarr.modules.gaming.services.platform import PlatformService
from streamarr.modules.media.schemas.media import PlatformRead

router = APIRouter()


@router.get("", response_model=list[PlatformRead])
async def list_platforms(
    db: DatabaseSession,
    current_user: CurrentUser,
    response: Response,
    permissions: UserPermissionsDep,
    library_only: bool = False,
):
    """Optionally scope the platform row without exposing the admin configuration."""
    platforms = await PlatformService(db).list_all()
    if library_only or not current_user.is_superuser:
        allowed = await offered_platforms(db, permissions)
        platforms = [p for p in platforms if normalize_platform(p.name) in allowed]
        response.headers["Cache-Control"] = "private, no-cache"
    else:
        response.headers["Cache-Control"] = "private, max-age=3600"
    result = []
    for platform in platforms:
        row = PlatformRead.model_validate(platform)
        spec = platform_spec(normalize_platform(platform.name))
        row.experimental = bool(spec and spec.experimental)
        result.append(row)
    return result
