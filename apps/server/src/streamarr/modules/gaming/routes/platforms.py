"""Platform API endpoints."""

from fastapi import APIRouter, Response

from streamarr.api.dependencies import CurrentUser, DatabaseSession
from streamarr.modules.gaming.services.game_platforms import (
    normalize_platform,
    platform_spec,
)
from streamarr.modules.gaming.services.platform import PlatformService
from streamarr.modules.media.schemas.media import PlatformRead

router = APIRouter()


@router.get("", response_model=list[PlatformRead])
async def list_platforms(
    db: DatabaseSession, current_user: CurrentUser, response: Response
):
    """List all platforms."""
    platforms = await PlatformService(db).list_all()
    response.headers["Cache-Control"] = "private, max-age=3600"
    result = []
    for platform in platforms:
        row = PlatformRead.model_validate(platform)
        spec = platform_spec(normalize_platform(platform.name))
        row.experimental = bool(spec and spec.experimental)
        result.append(row)
    return result
