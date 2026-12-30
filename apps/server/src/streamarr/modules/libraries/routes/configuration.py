import inspect
import logging

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.api.dependencies import get_db_session
from streamarr.modules.auth.security.dependencies import (
    get_current_superuser,
)
from streamarr.modules.gaming.services import game_offerings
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
from streamarr.modules.libraries.types.categories import library_defaults
from streamarr.modules.libraries.types.shows import ShowLibraryPlugin

logger = logging.getLogger(__name__)

router = APIRouter()


async def _load_naming_config(
    config: LibraryConfigService, plugin_instance, prefix: str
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

    current_templates = await config.read_naming(prefix, schema_dict)
    return NamingConfig(schema=schema, current=current_templates)


# ============================================================================
# LIBRARY TYPE CONFIGURATION ENDPOINTS
# ============================================================================


async def _library_config(
    session: AsyncSession,
    library_type: str,
    model: type[MovieLibraryConfig]
    | type[ShowLibraryConfig]
    | type[SimpleLibraryConfig],
    update: MovieLibraryUpdate | ShowLibraryUpdate | SimpleLibraryUpdate | None = None,
):
    if model is SimpleLibraryConfig and library_type in _DEDICATED_CONFIG_TYPES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Use the dedicated /{library_type}/config endpoint instead",
        )
    plugin = _require_plugin(library_type)
    config = LibraryConfigService(session)
    prefix = f"plugin.{library_type}"
    if update is not None:
        fields = update.model_dump(exclude_none=True)
        if update.naming:
            fields["naming"] = plugin.naming_values(update.naming)
        if model is SimpleLibraryConfig:
            await game_offerings.configure(session, library_type, fields)
        if fields:
            await config.write_type_settings(prefix, fields)
        else:
            await session.commit()

    standard = library_defaults(library_type)
    defaults: dict[str, object] = {
        "enable_on_demand_downloads": standard.get("enable_on_demand_downloads", False),
        "favorite_cleanup": {},
    }
    if model is not SimpleLibraryConfig:
        defaults["allowed_languages"] = []
        defaults["favorite_optimization"] = {}
    if model is ShowLibraryConfig:
        for key in ("enable_prefetch_downloads", "hide_season_zero"):
            defaults[key] = standard[key]
    if library_type == "games":
        defaults["allowed_platforms"] = []
    values = await config.read_type_settings(prefix, defaults)
    for key in ("allowed_languages", "allowed_platforms"):
        if key in values and not isinstance(values[key], list):
            values[key] = []
    if library_type == "games":
        values.update(
            await game_offerings.selection(session, values["allowed_platforms"])
        )
    if not values["library_path"]:
        path = standard["library_path"]
        if model is SimpleLibraryConfig and hasattr(plugin, "get_default_path"):
            default = plugin.get_default_path()
            path = await default if inspect.isawaitable(default) else default
        values["library_path"] = path
    values["naming"] = await _load_naming_config(config, plugin, prefix)
    return model(**values)


# MOVIES LIBRARY CONFIG
@router.get("/movies/config", response_model=MovieLibraryConfig)
async def get_movie_library_config(
    session: AsyncSession = Depends(get_db_session),
    current_user=Depends(get_current_superuser),
):
    """Get complete movie library configuration."""
    return await _library_config(session, "movies", MovieLibraryConfig)


@router.put("/movies/config", response_model=MovieLibraryConfig)
async def update_movie_library_config(
    update: MovieLibraryUpdate,
    session: AsyncSession = Depends(get_db_session),
    current_user=Depends(get_current_superuser),
):
    """Update movie library configuration."""
    return await _library_config(session, "movies", MovieLibraryConfig, update)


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

    folder, file_name = await movie_plugin.preview_names(
        sample_media_info,
        naming_templates,
        tmdb_id=603,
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
    return await _library_config(session, "shows", ShowLibraryConfig)


@router.put("/shows/config", response_model=ShowLibraryConfig)
async def update_show_library_config(
    update: ShowLibraryUpdate,
    session: AsyncSession = Depends(get_db_session),
    current_user=Depends(get_current_superuser),
):
    """Update show library configuration."""
    return await _library_config(session, "shows", ShowLibraryConfig, update)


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

    folder, file_name = await show_plugin.preview_names(
        sample_media_info,
        naming_templates,
        probe_data=sample_probe_data,
        release_group="DEFLATE",
    )
    template = naming_templates.get("season_folder")
    season_folder = await show_plugin.suggest_season_folder_name(
        1, template=template if isinstance(template, str) else None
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
    return await _library_config(session, library_type.lower(), SimpleLibraryConfig)


@router.put("/{library_type}/config", response_model=SimpleLibraryConfig)
async def update_generic_library_config(
    library_type: str,
    update: SimpleLibraryUpdate,
    session: AsyncSession = Depends(get_db_session),
    current_user=Depends(get_current_superuser),
):
    """Update configuration for a simple library type."""
    return await _library_config(
        session, library_type.lower(), SimpleLibraryConfig, update
    )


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

    folder, file_name = await plugin_instance.preview_names(
        plugin_instance.get_preview_data(), naming_templates
    )
    full_path = f"{folder}/{file_name}" if folder and file_name else None

    return NamingPreviewResponse(folder=folder, file=file_name, full_path=full_path)
