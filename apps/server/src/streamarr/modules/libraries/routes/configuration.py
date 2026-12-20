import inspect
import logging

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.api.dependencies import get_db_session
from streamarr.modules.auth.security.dependencies import (
    get_current_superuser,
)
from streamarr.modules.libraries.schemas.library import (
    MovieLibraryConfig,
    MovieLibraryUpdate,
    NamingConfig,
    NamingPreviewResponse,
    NamingSchema,
    NamingVariable,
    ShowLibraryConfig,
    ShowLibraryUpdate,
    SimpleLibraryConfig,
    SimpleLibraryUpdate,
)
from streamarr.modules.libraries.services.library import LibraryConfigService
from streamarr.modules.libraries.types import get_plugin_instance
from streamarr.modules.libraries.types.base import LibraryBase
from streamarr.modules.libraries.types.shows import ShowLibraryPlugin
from streamarr.modules.settings.services.store import SettingsService

logger = logging.getLogger(__name__)

router = APIRouter()


async def _load_naming_config(
    settings_service: SettingsService, plugin_instance, prefix: str
) -> NamingConfig:
    """Load naming configuration with schema and current templates."""
    schema_dict = plugin_instance.get_naming_schema()
    get_preview = getattr(plugin_instance, "get_preview_data", None)
    preview = get_preview() if callable(get_preview) else {}

    variables = [
        NamingVariable(
            name=var["name"],
            description=var["description"],
            example=str(var.get("example", preview.get(var["name"], ""))),
        )
        for var in schema_dict.get("variables", [])
    ]

    schema = NamingSchema(
        variables=variables,
        defaults=schema_dict.get("defaults", {}),
        options=schema_dict.get("options", {}),
    )

    current_templates = {}
    for key in schema_dict.get("defaults", {}).keys():
        setting_key = f"{prefix}.naming.{key}"
        value = await settings_service.get(setting_key)
        if value:
            current_templates[key] = value
        else:
            current_templates[key] = schema_dict.get("defaults", {}).get(key, "")

    replace_illegal = await settings_service.get(
        f"{prefix}.naming.replace_illegal_characters"
    )
    colon_replacement = await settings_service.get(f"{prefix}.naming.colon_replacement")

    current_templates["replace_illegal_characters"] = (
        replace_illegal if replace_illegal is not None else True
    )
    current_templates["colon_replacement"] = (
        colon_replacement if colon_replacement is not None else " - "
    )

    return NamingConfig(schema=schema, current=current_templates)


async def _save_naming_config(
    settings_service: SettingsService, prefix: str, naming_update: dict
):
    """Save naming configuration to database."""
    for key, value in naming_update.items():
        await settings_service.set(f"{prefix}.naming.{key}", value)


# ============================================================================
# LIBRARY TYPE CONFIGURATION ENDPOINTS
# ============================================================================


# MOVIES LIBRARY CONFIG
@router.get("/movies/config", response_model=MovieLibraryConfig)
async def get_movie_library_config(
    session: AsyncSession = Depends(get_db_session),
    current_user=Depends(get_current_superuser),
):
    """Get complete movie library configuration."""
    settings_service = SettingsService(session)

    library_path, enable_library = await LibraryConfigService(session).read_storage(
        "plugin.movies"
    )
    enable_on_demand = await settings_service.get(
        "plugin.movies.enable_on_demand_downloads"
    )
    allowed_languages = await settings_service.get(
        "plugin.movies.allowed_languages", []
    )

    movie_plugin = get_plugin_instance("MOVIES")
    naming_config = await _load_naming_config(
        settings_service, movie_plugin, "plugin.movies"
    )

    return MovieLibraryConfig(
        library_path=library_path or "/library/movies",
        enable_library=enable_library,
        enable_on_demand_downloads=enable_on_demand
        if enable_on_demand is not None
        else False,
        naming=naming_config,
        allowed_languages=allowed_languages
        if isinstance(allowed_languages, list)
        else [],
    )


@router.put("/movies/config", response_model=MovieLibraryConfig)
async def update_movie_library_config(
    update: MovieLibraryUpdate,
    session: AsyncSession = Depends(get_db_session),
    current_user=Depends(get_current_superuser),
):
    """Update movie library configuration."""
    settings_service = SettingsService(session)

    await LibraryConfigService(session).write_type_settings(
        "plugin.movies",
        {
            "library_path": update.library_path,
            "enable_library": update.enable_library,
            "enable_on_demand_downloads": update.enable_on_demand_downloads,
            "allowed_languages": update.allowed_languages,
        },
    )

    if update.naming:
        await _save_naming_config(settings_service, "plugin.movies", update.naming)

    return await get_movie_library_config(session, current_user)


def _require_plugin(library_type: str) -> LibraryBase:
    try:
        plugin = get_plugin_instance(library_type.upper())
    except (KeyError, ValueError):
        plugin = None
    if plugin is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No library plugin found for type '{library_type}'",
        )
    return plugin


def _template(options: dict[str, str | bool], key: str) -> str | None:
    value = options.get(key)
    return value if isinstance(value, str) else None


@router.post("/movies/preview-naming", response_model=NamingPreviewResponse)
async def preview_movie_naming(
    naming_templates: dict[str, str | bool],
    session: AsyncSession = Depends(get_db_session),
    current_user=Depends(get_current_superuser),
):
    """Preview movie naming."""
    movie_plugin = _require_plugin("MOVIES")

    sample_media_info = {
        "title": "The Matrix",
        "year": 1999,
        "tmdb_id": 603,
        "imdb_id": "tt0133093",
    }

    sample_probe_data = {
        "resolution": "1080p",
        "video_codec": "x264",
        "audio_codec": "DTS",
        "audio_channels": "5.1",
        "hdr_format": None,
    }

    folder_template = _template(naming_templates, "folder")
    file_template = _template(naming_templates, "file")

    folder = await movie_plugin.suggest_folder_name(
        sample_media_info, template=folder_template, tmdb_id=603
    )

    file_name = await movie_plugin.suggest_file_name(
        sample_media_info,
        template=file_template,
        probe_data=sample_probe_data,
        release_group="SPARKS",
    )

    full_path = f"{folder}/{file_name}.mkv" if folder and file_name else None

    return NamingPreviewResponse(folder=folder, file=file_name, full_path=full_path)


# SHOWS LIBRARY
@router.get("/shows/config", response_model=ShowLibraryConfig)
async def get_show_library_config(
    session: AsyncSession = Depends(get_db_session),
    current_user=Depends(get_current_superuser),
):
    """Get complete show library configuration."""
    settings_service = SettingsService(session)

    library_path, enable_library = await LibraryConfigService(session).read_storage(
        "plugin.shows"
    )
    enable_on_demand = await settings_service.get(
        "plugin.shows.enable_on_demand_downloads"
    )
    enable_prefetch = await settings_service.get(
        "plugin.shows.enable_prefetch_downloads"
    )
    hide_season_zero = await settings_service.get("plugin.shows.hide_season_zero")
    allowed_languages = await settings_service.get("plugin.shows.allowed_languages", [])

    show_plugin = get_plugin_instance("SHOWS")
    naming_config = await _load_naming_config(
        settings_service, show_plugin, "plugin.shows"
    )

    return ShowLibraryConfig(
        library_path=library_path or "/library/shows",
        enable_library=enable_library,
        enable_on_demand_downloads=enable_on_demand
        if enable_on_demand is not None
        else False,
        enable_prefetch_downloads=enable_prefetch
        if enable_prefetch is not None
        else False,
        hide_season_zero=hide_season_zero if hide_season_zero is not None else True,
        naming=naming_config,
        allowed_languages=allowed_languages
        if isinstance(allowed_languages, list)
        else [],
    )


@router.put("/shows/config", response_model=ShowLibraryConfig)
async def update_show_library_config(
    update: ShowLibraryUpdate,
    session: AsyncSession = Depends(get_db_session),
    current_user=Depends(get_current_superuser),
):
    """Update show library configuration."""
    settings_service = SettingsService(session)

    await LibraryConfigService(session).write_type_settings(
        "plugin.shows",
        {
            "library_path": update.library_path,
            "enable_library": update.enable_library,
            "enable_on_demand_downloads": update.enable_on_demand_downloads,
            "enable_prefetch_downloads": update.enable_prefetch_downloads,
            "hide_season_zero": update.hide_season_zero,
            "allowed_languages": update.allowed_languages,
        },
    )

    if update.naming:
        await _save_naming_config(settings_service, "plugin.shows", update.naming)

    return await get_show_library_config(session, current_user)


@router.post("/shows/preview-naming", response_model=NamingPreviewResponse)
async def preview_show_naming(
    naming_templates: dict[str, str | bool],
    session: AsyncSession = Depends(get_db_session),
    current_user=Depends(get_current_superuser),
):
    """Preview show naming."""
    show_plugin = _require_plugin("SHOWS")
    if not isinstance(show_plugin, ShowLibraryPlugin):
        raise HTTPException(status_code=500, detail="Invalid shows plugin")

    sample_media_info = {
        "title": "Breaking Bad",
        "show_title": "Breaking Bad",
        "year": 2008,
        "tvdb_id": 81189,
        "season": 1,
        "episode": 1,
        "episode_title": "Pilot",
    }

    sample_probe_data = {
        "resolution": "1080p",
        "video_codec": "x265",
        "audio_codec": "AAC",
        "audio_channels": "2.0",
        "hdr_format": None,
    }

    folder_template = _template(naming_templates, "folder") or _template(
        naming_templates, "series_folder"
    )
    season_folder_template = _template(naming_templates, "season_folder")
    file_template = _template(naming_templates, "file") or _template(
        naming_templates, "episode_file"
    )

    folder = await show_plugin.suggest_folder_name(
        sample_media_info, template=folder_template
    )

    season_folder = await show_plugin.suggest_season_folder_name(
        1, template=season_folder_template
    )

    file_name = await show_plugin.suggest_file_name(
        sample_media_info,
        template=file_template,
        probe_data=sample_probe_data,
        release_group="DEFLATE",
    )

    full_path = (
        f"{folder}/{season_folder}/{file_name}.mkv"
        if folder and season_folder and file_name
        else None
    )

    return NamingPreviewResponse(
        folder=folder, season_folder=season_folder, file=file_name, full_path=full_path
    )


# ============================================================================
# GENERIC LIBRARY CONFIG (games, music, books, audiobooks, etc.)
# ============================================================================

# Set of library types that have dedicated endpoints above
_DEDICATED_CONFIG_TYPES = {"movies", "shows"}


@router.get("/{library_type}/config", response_model=SimpleLibraryConfig)
async def get_generic_library_config(
    library_type: str,
    session: AsyncSession = Depends(get_db_session),
    current_user=Depends(get_current_superuser),
):
    """Get configuration for a simple library type (games, music, books, audiobooks, etc.)."""
    library_type_lower = library_type.lower()

    if library_type_lower in _DEDICATED_CONFIG_TYPES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Use the dedicated /{library_type_lower}/config endpoint instead",
        )

    plugin_instance = _require_plugin(library_type)

    settings_service = SettingsService(session)
    prefix = f"plugin.{library_type_lower}"

    library_path, enable_library = await LibraryConfigService(session).read_storage(
        prefix
    )
    enable_on_demand = await settings_service.get(
        f"{prefix}.enable_on_demand_downloads"
    )

    default_path = f"/library/{library_type_lower}"
    if hasattr(plugin_instance, "get_default_path"):
        maybe_default_path = plugin_instance.get_default_path()
        default_path = (
            await maybe_default_path
            if inspect.isawaitable(maybe_default_path)
            else maybe_default_path
        )

    naming_config = await _load_naming_config(settings_service, plugin_instance, prefix)

    return SimpleLibraryConfig(
        library_path=library_path or default_path,
        enable_library=enable_library,
        enable_on_demand_downloads=enable_on_demand
        if enable_on_demand is not None
        else False,
        naming=naming_config,
    )


@router.put("/{library_type}/config", response_model=SimpleLibraryConfig)
async def update_generic_library_config(
    library_type: str,
    update: SimpleLibraryUpdate,
    session: AsyncSession = Depends(get_db_session),
    current_user=Depends(get_current_superuser),
):
    """Update configuration for a simple library type."""
    library_type_lower = library_type.lower()

    if library_type_lower in _DEDICATED_CONFIG_TYPES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Use the dedicated /{library_type_lower}/config endpoint instead",
        )

    _require_plugin(library_type)

    settings_service = SettingsService(session)
    prefix = f"plugin.{library_type_lower}"

    await LibraryConfigService(session).write_type_settings(
        prefix,
        {
            "library_path": update.library_path,
            "enable_library": update.enable_library,
            "enable_on_demand_downloads": update.enable_on_demand_downloads,
        },
    )

    if update.naming:
        await _save_naming_config(settings_service, prefix, update.naming)

    return await get_generic_library_config(library_type, session, current_user)


@router.post("/{library_type}/preview-naming", response_model=NamingPreviewResponse)
async def preview_generic_naming(
    library_type: str,
    naming_templates: dict[str, str | bool],
    session: AsyncSession = Depends(get_db_session),
    current_user=Depends(get_current_superuser),
):
    """Preview naming for a simple library type."""
    library_type_lower = library_type.lower()

    if library_type_lower in _DEDICATED_CONFIG_TYPES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Use the dedicated /{library_type_lower}/preview-naming endpoint instead",
        )

    plugin_instance = _require_plugin(library_type)

    sample_media_info = {
        "title": "Sample Title",
        "year": 2024,
    }

    folder_template = _template(naming_templates, "folder")
    file_template = _template(naming_templates, "file")

    folder = await plugin_instance.suggest_folder_name(
        sample_media_info, template=folder_template
    )

    file_name = await plugin_instance.suggest_file_name(
        sample_media_info, template=file_template
    )

    full_path = f"{folder}/{file_name}" if folder and file_name else None

    return NamingPreviewResponse(folder=folder, file=file_name, full_path=full_path)
