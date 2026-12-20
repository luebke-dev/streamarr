import logging

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.api.dependencies import get_db_session
from streamarr.modules.acquisition.schemas.scoring import (
    MovieScoringConfig,
    QualityProfile,
    ShowScoringConfig,
)
from streamarr.modules.auth.security.dependencies import get_current_superuser
from streamarr.modules.settings.services.store import SettingsService

logger = logging.getLogger(__name__)

router = APIRouter()


# ============================================================================
# SCORING CONFIGURATION ENDPOINTS
# ============================================================================

_SCORING_CONFIG_KEYS: dict[str, str] = {
    "movies": "scoring.config.movies",
    "shows": "scoring.config.shows",
}


@router.get("/movies/scoring")
async def get_movie_scoring_config(
    session: AsyncSession = Depends(get_db_session),
    current_user=Depends(get_current_superuser),
):
    """Get scoring configuration for movies (admin only)."""
    settings_service = SettingsService(session)
    raw = await settings_service.get(_SCORING_CONFIG_KEYS["movies"], None)
    if raw is None:
        return MovieScoringConfig().model_dump(by_alias=True)
    try:
        return MovieScoringConfig.model_validate(raw).model_dump(by_alias=True)
    except Exception:
        return MovieScoringConfig().model_dump(by_alias=True)


@router.put("/movies/scoring")
async def update_movie_scoring_config(
    config_data: dict,
    session: AsyncSession = Depends(get_db_session),
    current_user=Depends(get_current_superuser),
):
    """Update scoring configuration for movies (admin only)."""
    try:
        config = MovieScoringConfig.model_validate(config_data)
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(e)
        )
    settings_service = SettingsService(session)
    await settings_service.set(
        _SCORING_CONFIG_KEYS["movies"], config.model_dump(by_alias=True)
    )
    return config.model_dump(by_alias=True)


@router.post("/movies/scoring/reset")
async def reset_movie_scoring_config(
    session: AsyncSession = Depends(get_db_session),
    current_user=Depends(get_current_superuser),
):
    """Reset movie scoring configuration to defaults (admin only)."""
    config = MovieScoringConfig()
    settings_service = SettingsService(session)
    await settings_service.set(
        _SCORING_CONFIG_KEYS["movies"], config.model_dump(by_alias=True)
    )
    return config.model_dump(by_alias=True)


@router.get("/shows/scoring")
async def get_show_scoring_config(
    session: AsyncSession = Depends(get_db_session),
    current_user=Depends(get_current_superuser),
):
    """Get scoring configuration for shows (admin only)."""
    settings_service = SettingsService(session)
    raw = await settings_service.get(_SCORING_CONFIG_KEYS["shows"], None)
    if raw is None:
        return ShowScoringConfig().model_dump(by_alias=True)
    try:
        return ShowScoringConfig.model_validate(raw).model_dump(by_alias=True)
    except Exception:
        return ShowScoringConfig().model_dump(by_alias=True)


@router.put("/shows/scoring")
async def update_show_scoring_config(
    config_data: dict,
    session: AsyncSession = Depends(get_db_session),
    current_user=Depends(get_current_superuser),
):
    """Update scoring configuration for shows (admin only)."""
    try:
        config = ShowScoringConfig.model_validate(config_data)
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(e)
        )
    settings_service = SettingsService(session)
    await settings_service.set(
        _SCORING_CONFIG_KEYS["shows"], config.model_dump(by_alias=True)
    )
    return config.model_dump(by_alias=True)


@router.post("/shows/scoring/reset")
async def reset_show_scoring_config(
    session: AsyncSession = Depends(get_db_session),
    current_user=Depends(get_current_superuser),
):
    """Reset show scoring configuration to defaults (admin only)."""
    config = ShowScoringConfig()
    settings_service = SettingsService(session)
    await settings_service.set(
        _SCORING_CONFIG_KEYS["shows"], config.model_dump(by_alias=True)
    )
    return config.model_dump(by_alias=True)


# ============================================================================
# QUALITY PROFILE ENDPOINTS (Sonarr-style ordered list + cutoff)
#
# One profile per media type + an optional "favorites" variant. Favorites
# fall back to the standard profile, which falls back to a built-in default.
# Legacy /scoring endpoints above are preserved (they feed the additive
# within-rung tiebreaker via QualityProfile.scoring).
# ============================================================================

# profile type segment -> representative MediaType name for ladder/default
_PROFILE_TYPE_MEDIA = {
    "movies": "MOVIES",
    "shows": "SHOWS",
    "music": "MUSIC",
    "books": "BOOKS",
    "games": "GAMES",
}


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
    """Get the stored quality profile (or the built-in default)."""
    from streamarr.modules.acquisition.services.quality_profile import (
        QualityProfileService,
        default_profile,
    )

    _validate_profile_type(profile_type)
    svc = QualityProfileService(session)
    settings_service = SettingsService(session)
    raw = await settings_service.get(
        svc.settings_key(profile_type, favorites=favorites), None
    )
    if raw is None:
        return default_profile(_PROFILE_TYPE_MEDIA[profile_type]).model_dump()
    try:
        return QualityProfile.model_validate(raw).model_dump()
    except Exception:
        return default_profile(_PROFILE_TYPE_MEDIA[profile_type]).model_dump()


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
