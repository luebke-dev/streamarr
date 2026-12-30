import logging
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.api.dependencies import get_db_session
from streamarr.modules.acquisition.schemas.scoring import (
    VIDEO_SCORING_CONFIGS,
    QualityProfile,
)
from streamarr.modules.auth.security.dependencies import get_current_superuser
from streamarr.modules.libraries.types.categories import DOWNLOADABLE_CATEGORIES
from streamarr.modules.settings.services.store import SettingsService

logger = logging.getLogger(__name__)

router = APIRouter()


# ============================================================================
# SCORING CONFIGURATION ENDPOINTS
# ============================================================================

VideoKind = Literal["movies", "shows"]


@router.get("/{kind}/scoring")
async def get_scoring_config(
    kind: VideoKind,
    session: AsyncSession = Depends(get_db_session),
    current_user=Depends(get_current_superuser),
):
    """Return the full scoring configuration, including omitted defaults."""
    schema = VIDEO_SCORING_CONFIGS[kind]
    raw = await SettingsService(session).get(f"scoring.config.{kind}", None)
    try:
        config = schema.model_validate(raw or {})
    except ValidationError:
        config = schema()
    return config.model_dump(by_alias=True)


@router.put("/{kind}/scoring")
async def update_scoring_config(
    kind: VideoKind,
    config_data: dict,
    session: AsyncSession = Depends(get_db_session),
    current_user=Depends(get_current_superuser),
):
    """Save validated scoring rules for a video library."""
    try:
        config = VIDEO_SCORING_CONFIGS[kind].model_validate(config_data)
    except ValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
    data = config.model_dump(by_alias=True)
    await SettingsService(session).set(f"scoring.config.{kind}", data)
    return data


@router.post("/{kind}/scoring/reset")
async def reset_scoring_config(
    kind: VideoKind,
    session: AsyncSession = Depends(get_db_session),
    current_user=Depends(get_current_superuser),
):
    """Reset the library's scoring rules to its defaults."""
    defaults = VIDEO_SCORING_CONFIGS[kind]().model_dump(by_alias=True)
    await SettingsService(session).set(f"scoring.config.{kind}", defaults)
    return defaults


# ============================================================================
# QUALITY PROFILE ENDPOINTS (Sonarr-style ordered list + cutoff)
#
# One profile per media type + an optional "favorites" variant. Favorites
# fall back to the standard profile, which falls back to a built-in default.
# Legacy /scoring endpoints above are preserved (they feed the additive
# within-rung tiebreaker via QualityProfile.scoring).
# ============================================================================

# profile type segment -> representative MediaType name for ladder/default
_PROFILE_TYPE_MEDIA = {kind.lower(): kind for kind in DOWNLOADABLE_CATEGORIES}


def _validate_profile_type(profile_type: str) -> str:
    if profile_type not in _PROFILE_TYPE_MEDIA:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Unknown quality profile type '{profile_type}'",
        )
    return profile_type


@router.get("/quality-profiles/{profile_type}/qualities")
async def list_profile_qualities(
    profile_type: str,
    current_user=Depends(get_current_superuser),
):
    """Canonical ordered quality ladder for a profile type (for the UI)."""
    from streamarr.modules.libraries.types.quality import qualities_for_media_type

    _validate_profile_type(profile_type)
    media_type = _PROFILE_TYPE_MEDIA[profile_type]
    return [
        {"id": d.id, "label": d.label, "kind": d.kind.value}
        for d in qualities_for_media_type(media_type)
    ]


@router.get("/quality-profiles/{profile_type}")
async def get_quality_profile(
    profile_type: str,
    favorites: bool = False,
    session: AsyncSession = Depends(get_db_session),
    current_user=Depends(get_current_superuser),
):
    """Show the same profile that release selection uses, including inheritance."""
    from streamarr.modules.acquisition.services.quality_profile import (
        QualityProfileService,
    )

    _validate_profile_type(profile_type)
    profile = await QualityProfileService(session).get_profile(
        _PROFILE_TYPE_MEDIA[profile_type], favorite=favorites
    )
    return profile.model_dump()


@router.put("/quality-profiles/{profile_type}")
async def update_quality_profile(
    profile_type: str,
    config_data: dict,
    favorites: bool = False,
    session: AsyncSession = Depends(get_db_session),
    current_user=Depends(get_current_superuser),
):
    """Create/update a quality profile (admin only)."""
    from streamarr.modules.acquisition.services.quality_profile import (
        QualityProfileService,
    )

    _validate_profile_type(profile_type)
    try:
        profile = QualityProfile.model_validate(config_data)
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(e)
        )
    svc = QualityProfileService(session)
    settings_service = SettingsService(session)
    await settings_service.set(
        svc.settings_key(profile_type, favorites=favorites),
        profile.model_dump(),
    )
    return profile.model_dump()


@router.post("/quality-profiles/{profile_type}/reset")
async def reset_quality_profile(
    profile_type: str,
    favorites: bool = False,
    session: AsyncSession = Depends(get_db_session),
    current_user=Depends(get_current_superuser),
):
    """Reset a quality profile to the built-in default (admin only).

    For the favorites variant this clears the override so it falls back to
    the standard profile.
    """
    from streamarr.modules.acquisition.services.quality_profile import (
        QualityProfileService,
        default_profile,
    )

    _validate_profile_type(profile_type)
    svc = QualityProfileService(session)
    settings_service = SettingsService(session)
    key = svc.settings_key(profile_type, favorites=favorites)
    if favorites:
        # Clearing the favorites override = fall back to the standard profile.
        await settings_service.delete(key)
        return {"cleared": True}
    profile = default_profile(_PROFILE_TYPE_MEDIA[profile_type])
    await settings_service.set(key, profile.model_dump())
    return profile.model_dump()
