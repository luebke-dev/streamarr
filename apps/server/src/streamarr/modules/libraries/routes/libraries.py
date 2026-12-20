"""Library browsing, administration and scans."""

import json
import logging
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel

import streamarr.integrations.plugins as plugin_facade
from streamarr.api.dependencies import DatabaseSession
from streamarr.api.utils import get_user_locale
from streamarr.integrations.plugins import get_registered_plugins, get_registry
from streamarr.modules.admin.schemas.activity_log import ActivityLogCreate
from streamarr.modules.admin.services.activity_log import ActivityLogService
from streamarr.modules.auth.security.dependencies import (
    get_current_superuser,
    get_current_user,
)
from streamarr.modules.libraries.schemas.library import (
    LibraryCreate,
    LibraryFolderEntry,
    LibraryFolderPolicy,
    LibraryFolderResponse,
    LibraryFolderValidationRequest,
    LibraryFolderValidationResponse,
    LibraryMediaFolder,
    LibraryMediaFolderAdd,
    LibraryMediaFoldersResponse,
    LibraryOptions,
    LibraryPathMigrationRequest,
    LibraryPathMigrationResponse,
    LibraryPhysicalPathResponse,
    LibraryRead,
    LibraryScanRequest,
    LibraryScanResponse,
    LibraryUIConfig,
    LibraryUpdate,
)
from streamarr.modules.libraries.services.library import (
    LibraryService,
)
from streamarr.modules.libraries.services.library_paths import (
    library_root_paths,
    parse_library_settings,
)
from streamarr.modules.libraries.services.library_post_scan import (
    PostScanEnqueuers,
    dispatch_post_scan,
)
from streamarr.modules.libraries.services.library_scanner import (
    LibraryScanIncompleteError,
)
from streamarr.modules.libraries.types import get_plugin_instance

logger = logging.getLogger(__name__)

router = APIRouter()


# Helper Functions


# ============================================================================
# LIBRARY PLUGINS ENDPOINT
# ============================================================================


class PluginInfo(BaseModel):
    """Information about a library plugin."""

    id: str
    name: str
    version: str
    description: str
    library_type: str
    builtin: bool = False


class LibraryTypeInfo(BaseModel):
    """Information about an available library type."""

    type: str
    label: str
    description: str | None = None
    plugin_id: str
    plugin_name: str


def _library_type_name_description(
    plugin_class, plugin_info, locale: str
) -> tuple[str, str]:
    translations = (
        plugin_info.load_translations(locale)
        if plugin_info and hasattr(plugin_info, "load_translations")
        else None
    )
    if translations:
        name = translations.get("name") or getattr(plugin_info, "name", None)
        description = translations.get("description")
    elif plugin_info:
        name = getattr(plugin_info, "name", None)
        manifest = getattr(plugin_info, "manifest", None)
        description = getattr(manifest, "description", None)
    else:
        name = None
        description = None

    if not name:
        plugin_instance = plugin_class()
        name = plugin_instance.get_name()
        description = getattr(
            plugin_instance,
            "get_description",
            lambda: f"{name} Library",
        )()
    return name, description or f"{name} Library"


def _library_type_entries(
    *,
    request: Request,
    registered: dict,
    registry_plugins: dict,
    existing_types: set,
) -> list[LibraryTypeInfo]:
    entries = []
    locale = get_user_locale(request)
    for library_type_str, plugin_class in registered.items():
        if library_type_str in existing_types:
            logger.debug("Skipping library type %s - already exists", library_type_str)
            continue

        plugin_id = library_type_str.lower()
        plugin_info = registry_plugins.get(plugin_id)
        if registry_plugins and plugin_info is None:
            logger.debug(
                "Skipping library type %s - no registry metadata", library_type_str
            )
            continue

        try:
            name, description = _library_type_name_description(
                plugin_class,
                plugin_info,
                locale,
            )
            entries.append(
                LibraryTypeInfo(
                    type=library_type_str,
                    label=name,
                    description=description,
                    plugin_id=plugin_id,
                    plugin_name=name,
                )
            )
        except Exception as e:
            logger.warning("Failed to load plugin for type %s: %s", library_type_str, e)
    return entries


@router.get("/types", response_model=list[LibraryTypeInfo])
async def list_library_types(
    request: Request,
    db: DatabaseSession,
    current_user=Depends(get_current_user),
):
    """
    List available library types from installed library plugins.
    Only returns types that have no library, including inactive slots.
    Returns translated names and descriptions based on Accept-Language header.

    Returns:
        List of available library types with metadata
    """
    registry = plugin_facade.get_registry()
    registry_plugins = getattr(registry, "_plugins", {})
    registered = plugin_facade.get_registered_plugins()

    service = LibraryService(db)
    existing_libraries = await service.list_libraries()
    existing_types = {lib.type for lib in existing_libraries}

    logger.info("Found %s registered library plugins", len(registered))
    logger.info("Existing library types: %s", existing_types)

    library_types = _library_type_entries(
        request=request,
        registered=registered,
        registry_plugins=registry_plugins,
        existing_types=existing_types,
    )

    logger.info(
        "Returning %s library types (filtered from %s)",
        len(library_types),
        len(registered),
    )
    return library_types


@router.get("/plugins", response_model=list[PluginInfo])
async def list_library_plugins(
    request: Request,
    library_type: str | None = None,
    current_user=Depends(get_current_superuser),
):
    """
    List available library plugins with translated names and descriptions.

    Args:
        request: Request object for locale detection
        library_type: Optional filter by library type (MOVIES, SHOWS, etc.)

    Returns:
        List of available plugins with translations
    """
    plugins = []
    registry = get_registry()
    locale = get_user_locale(request)
    for plugin_id, plugin_class in get_registered_plugins().items():
        try:
            plugin_instance = plugin_class()
            plugin_lib_type = plugin_instance.get_library_type()

            # Filter by type if provided
            if library_type and plugin_lib_type.upper() != library_type.upper():
                continue

            # Get version and description with fallbacks for library plugins
            version = getattr(plugin_instance, "get_version", lambda: "1.0.0")()
            description = getattr(
                plugin_instance,
                "get_description",
                lambda pi=plugin_instance: f"{pi.get_name()} plugin",
            )()

            plugin_info = registry.get_plugin(str(plugin_id).lower())
            translations = (
                plugin_info.load_translations(locale)
                if plugin_info and hasattr(plugin_info, "load_translations")
                else None
            )
            builtin = (
                getattr(getattr(plugin_info, "manifest", None), "builtin", True)
                if plugin_info
                else True
            )
            name = (translations or {}).get("name") or plugin_instance.get_name()
            description = (translations or {}).get("description") or description

            plugins.append(
                PluginInfo(
                    id=plugin_id,
                    name=name,
                    version=version,
                    description=description,
                    library_type=plugin_lib_type,
                    builtin=builtin,
                )
            )
        except Exception as e:
            logger.warning("Failed to load plugin %s: %s", plugin_id, e)
            continue

    return plugins


@router.get("/metadata-providers")
async def list_metadata_providers(
    request: Request,
    db: DatabaseSession,
    library_type: str | None = None,
    current_user=Depends(get_current_superuser),
):
    """
    List available and enabled metadata provider plugins with translated names and descriptions.

    Args:
        request: Request object for locale detection
        library_type: Optional filter by compatible library type (MOVIES, SHOWS, GAMES, etc.)
        db: Database session

    Returns:
        List of metadata provider plugins with translations and compatibility info
    """
    from streamarr.modules.metadata.services.metadata import (
        METADATA_PROVIDERS,
        MetadataService,
    )

    metadata_service = MetadataService(db)

    metadata_providers = []
    for domain, info in METADATA_PROVIDERS.items():
        supported_types = [t.upper() for t in info["media_types"]]

        if library_type and library_type.upper() not in supported_types:
            continue

        configured = await metadata_service.is_configured(domain)
        metadata_providers.append(
            {
                "domain": domain,
                "name": info["name"],
                "version": "1.0.0",
                "description": info["description"],
                "supported_media_types": supported_types,
                "configured": configured,
                "enabled": True,
            }
        )

    return {"metadata_providers": metadata_providers}


@router.get("/plugins/{plugin_id}/ui-config", response_model=LibraryUIConfig)
async def get_library_plugin_ui_config(
    plugin_id: str,
    current_user=Depends(get_current_user),
):
    """
    Get UI configuration for a library plugin.

    Returns icons and labels that should be used in the frontend for this library type.
    """
    try:
        # Get plugin instance
        plugin_instance = get_plugin_instance(plugin_id)

        if plugin_instance is None or not hasattr(plugin_instance, "get_library_icon"):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Plugin '{plugin_id}' is not a library plugin",
            )

        # Get UI configuration from plugin
        return LibraryUIConfig(
            library_icon=plugin_instance.get_library_icon(),
            item_icon=plugin_instance.get_item_icon(),
            play_button_icon=plugin_instance.get_play_button_icon(),
            play_button_label=plugin_instance.get_play_button_label(),
        )
    except Exception as e:
        logger.error("Error getting UI config for plugin %s: %s", plugin_id, e)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to get UI configuration",
        )


# ============================================================================
# LIBRARY CRUD ENDPOINTS
# ============================================================================


@router.post(
    "", response_model=LibraryRead, status_code=status.HTTP_201_CREATED, deprecated=True
)
async def create_library(
    library_data: LibraryCreate,
    db: DatabaseSession,
    current_user=Depends(get_current_superuser),
):
    """
    Create a new library.

    Requires superuser privileges.

    Note: Only one library per type is allowed.
    """
    service = LibraryService(db)

    # Convert enum to string value if needed
    library_type = (
        library_data.type.value
        if hasattr(library_data.type, "value")
        else library_data.type
    )

    # Check if a library with this type already exists
    existing = await service.get_library_by_type(library_type, include_disabled=True)
    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"A library of type '{library_type}' already exists: {existing.name}",
        )

    try:
        library = await service.create_library(
            name=library_data.name,
            type=library_type,
            plugin_id=library_data.plugin_id,
            path=library_data.path,
            enabled=library_data.enabled,
            settings=library_data.settings,
            description=library_data.description,
        )

        # Creator is a superuser, so no masking applies.
        return LibraryRead(**service.serialize_library(library, is_admin=True))
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.get("", response_model=list[LibraryRead])
async def list_libraries(
    db: DatabaseSession,
    enabled_only: bool = False,
    include_disabled: bool = False,
    current_user=Depends(get_current_user),
):
    """
    List all libraries.

    Query params:
    - enabled_only: If true, only return enabled libraries
    """
    service = LibraryService(db)
    # Admin-vs-user type filtering (disabled types hidden from non-admins) is
    # owned by the service so every listing endpoint shares one implementation.
    is_admin = getattr(current_user, "is_superuser", False)
    libraries = await service.list_visible_libraries(
        enabled_only=enabled_only,
        include_disabled=include_disabled,
        is_admin=is_admin,
    )

    logger.info("list_libraries: Returning %s libraries", len(libraries))

    # Response shaping incl. path/settings masking is delegated to the service
    # so non-admins never receive server filesystem paths.
    result = [
        LibraryRead(**service.serialize_library(lib, is_admin=is_admin))
        for lib in libraries
    ]

    logger.info("list_libraries: Returning %s libraries", len(result))
    if result:
        logger.info(
            "list_libraries: First library: %s (%s)", result[0].name, result[0].type
        )

    return result


def _resolve_library_subpath(
    library_path: str, relative_path: str | None = None
) -> Path:
    root = Path(library_path).expanduser().resolve()
    requested = root if not relative_path else (root / relative_path).resolve()
    if requested != root and root not in requested.parents:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Path is outside the library root",
        )
    return requested


def _parse_library_settings(raw_settings) -> dict:
    return parse_library_settings(raw_settings)


def _library_options_from_settings(raw_settings) -> LibraryOptions:
    settings = _parse_library_settings(raw_settings)
    raw_options = settings.get("options")
    if not isinstance(raw_options, dict):
        raw_options = {}
    return LibraryOptions(**raw_options)


def _library_folder_policy_from_settings(raw_settings) -> LibraryFolderPolicy:
    settings = _parse_library_settings(raw_settings)
    raw_policy = settings.get("folder_policy")
    if not isinstance(raw_policy, dict):
        raw_policy = {}
    return LibraryFolderPolicy(**raw_policy)


def _library_media_folder_paths(library) -> list[str]:
    return library_root_paths(library)


async def _media_folder_response(
    service: LibraryService, library
) -> LibraryMediaFoldersResponse:
    # Blocking existence/type checks are offloaded to threads inside the service.
    folders = [
        LibraryMediaFolder(**folder)
        for folder in await service.media_folder_status(library)
    ]
    return LibraryMediaFoldersResponse(
        library_guid=library.guid,
        folders=folders,
        total=len(folders),
    )


def _path_is_nested(path: Path, other: Path) -> bool:
    try:
        resolved_path = path.expanduser().resolve()
        resolved_other = other.expanduser().resolve()
    except OSError:
        resolved_path = path.expanduser().absolute()
        resolved_other = other.expanduser().absolute()
    return resolved_path != resolved_other and resolved_other in resolved_path.parents


async def _validate_library_folder_path(
    service: LibraryService,
    library,
    candidate_path: str,
) -> LibraryFolderValidationResponse:
    policy = _library_folder_policy_from_settings(library.settings)
    path_obj = Path(candidate_path).expanduser()
    normalized_path = str(path_obj)
    existing_paths = _library_media_folder_paths(library)
    primary_path = str(Path(library.path).expanduser())
    is_primary = normalized_path == primary_path
    is_duplicate = normalized_path in existing_paths

    # Blocking filesystem checks are offloaded to a thread by the service.
    probe = await service.probe_path(candidate_path)
    exists = probe["exists"]
    is_directory = probe["is_directory"]
    is_readable = probe["is_readable"]
    is_writable = probe["is_writable"]
    parent_exists = probe["parent_exists"]
    parent_writable = probe["parent_writable"]

    issues: list[str] = []
    warnings: list[str] = []
    if is_duplicate:
        issues.append("Folder is already configured for this library")
    if not policy.allow_nested_folders and not is_duplicate:
        candidate = Path(normalized_path)
        for existing_path in existing_paths:
            existing = Path(existing_path)
            if _path_is_nested(candidate, existing) or _path_is_nested(
                existing, candidate
            ):
                issues.append("Nested media folders are not allowed")
                break
    if not exists and policy.require_existing_paths:
        issues.append("Folder does not exist")
    elif not exists:
        warnings.append("Folder does not exist")
    elif not is_directory:
        issues.append("Path is not a directory")
    else:
        if (
            policy.excluded_folder_names
            and path_obj.name in policy.excluded_folder_names
        ):
            issues.append("Folder name is excluded by policy")
        if policy.require_readable_paths and not is_readable:
            issues.append("Folder is not readable")
        if policy.require_writable_paths and not is_writable:
            issues.append("Folder is not writable")
        elif not is_writable:
            warnings.append("Folder is not writable")
    if not parent_exists:
        warnings.append("Parent folder does not exist")
    elif not parent_writable:
        warnings.append("Parent folder is not writable")

    return LibraryFolderValidationResponse(
        library_guid=library.guid,
        path=candidate_path,
        normalized_path=normalized_path,
        exists=exists,
        is_directory=is_directory,
        is_readable=is_readable,
        is_writable=is_writable,
        parent_exists=parent_exists,
        parent_writable=parent_writable,
        is_duplicate=is_duplicate,
        is_primary=is_primary,
        is_valid=not issues,
        issues=issues,
        warnings=warnings,
    )


@router.get("/{library_guid}/paths", response_model=LibraryPhysicalPathResponse)
async def get_library_physical_path(
    library_guid: uuid.UUID,
    db: DatabaseSession,
    current_user=Depends(get_current_superuser),
):
    """Return physical path status for a library. Superuser only."""
    service = LibraryService(db)
    library = await service.get_library(library_guid)
    if not library:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Library not found"
        )

    root = Path(library.path).expanduser()
    return LibraryPhysicalPathResponse(
        library_guid=library.guid,
        path=str(root),
        exists=root.exists(),
        is_directory=root.is_dir(),
    )


@router.post(
    "/{library_guid}/paths/migrate", response_model=LibraryPathMigrationResponse
)
async def migrate_library_path(
    library_guid: uuid.UUID,
    body: LibraryPathMigrationRequest,
    db: DatabaseSession,
    current_user=Depends(get_current_superuser),
):
    """Preview or migrate a library's primary path."""
    service = LibraryService(db)
    library = await service.get_library(library_guid)
    if not library:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Library not found"
        )

    previous_path = str(Path(library.path).expanduser())
    validation = await _validate_library_folder_path(service, library, body.path)
    if validation.issues:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "message": "New library path is not valid",
                "issues": validation.issues,
                "warnings": validation.warnings,
            },
        )

    settings = _parse_library_settings(library.settings)
    raw_folders = settings.get("media_folders")
    folders = (
        [str(path) for path in raw_folders] if isinstance(raw_folders, list) else []
    )

    if not body.validate_only:
        if body.keep_existing_as_media_folder and previous_path not in folders:
            folders.append(previous_path)
        settings["media_folders"] = [
            folder for folder in folders if folder != validation.normalized_path
        ]
        library.path = validation.normalized_path
        # Settings persistence (mutate + commit) is centralized in the service.
        await service.replace_settings(library, settings)
        await ActivityLogService(db).create(
            ActivityLogCreate(
                event_type="library.path_migrate",
                message=f"Migrated library path for {library.name}",
                entity_type="library",
                entity_guid=library.guid,
                extra_data=json.dumps(
                    {
                        "previous_path": previous_path,
                        "new_path": validation.normalized_path,
                        "kept_existing_as_media_folder": body.keep_existing_as_media_folder,
                    },
                    sort_keys=True,
                ),
            ),
            actor_guid=current_user.guid,
        )
        folders = _library_media_folder_paths(library)[1:]

    return LibraryPathMigrationResponse(
        library_guid=library.guid,
        previous_path=previous_path,
        new_path=validation.normalized_path,
        migrated=not body.validate_only,
        validation=validation,
        media_folders=folders,
    )


@router.get("/{library_guid}/folders", response_model=LibraryFolderResponse)
async def list_library_folder(
    library_guid: uuid.UUID,
    db: DatabaseSession,
    relative_path: str | None = None,
    current_user=Depends(get_current_superuser),
):
    """List folders/files beneath a library path. Superuser only."""
    service = LibraryService(db)
    library = await service.get_library(library_guid)
    if not library:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Library not found"
        )

    root = Path(library.path).expanduser().resolve()
    requested = _resolve_library_subpath(library.path, relative_path)
    if not requested.exists():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Folder not found",
        )
    if not requested.is_dir():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Path is not a directory",
        )

    # The directory walk (iterdir/stat) is offloaded to a thread by the service.
    entries = [
        LibraryFolderEntry(**entry)
        for entry in await service.list_directory_entries(requested, root)
    ]

    return LibraryFolderResponse(
        library_guid=library.guid,
        root_path=str(root),
        relative_path=str(requested.relative_to(root)) if requested != root else "",
        entries=entries,
    )


@router.get("/{library_guid}/media-folders", response_model=LibraryMediaFoldersResponse)
async def list_library_media_folders(
    library_guid: uuid.UUID,
    db: DatabaseSession,
    current_user=Depends(get_current_superuser),
):
    """List configured media folders for a library."""
    service = LibraryService(db)
    library = await service.get_library(library_guid)
    if not library:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Library not found"
        )
    return await _media_folder_response(service, library)


@router.get("/{library_guid}/folder-policy", response_model=LibraryFolderPolicy)
async def get_library_folder_policy(
    library_guid: uuid.UUID,
    db: DatabaseSession,
    current_user=Depends(get_current_superuser),
):
    """Return folder validation policy for a library."""
    service = LibraryService(db)
    library = await service.get_library(library_guid)
    if not library:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Library not found"
        )
    return _library_folder_policy_from_settings(library.settings)


@router.put("/{library_guid}/folder-policy", response_model=LibraryFolderPolicy)
async def update_library_folder_policy(
    library_guid: uuid.UUID,
    policy: LibraryFolderPolicy,
    db: DatabaseSession,
    current_user=Depends(get_current_superuser),
):
    """Update folder validation policy for a library."""
    service = LibraryService(db)
    library = await service.get_library(library_guid)
    if not library:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Library not found"
        )

    settings = _parse_library_settings(library.settings)
    settings["folder_policy"] = policy.model_dump()
    await service.replace_settings(library, settings)
    await ActivityLogService(db).create(
        ActivityLogCreate(
            event_type="library.folder_policy_update",
            message=f"Updated folder policy for library {library.name}",
            entity_type="library",
            entity_guid=library.guid,
            extra_data=json.dumps(policy.model_dump(), sort_keys=True),
        ),
        actor_guid=current_user.guid,
    )
    return _library_folder_policy_from_settings(library.settings)


@router.post(
    "/{library_guid}/media-folders/validate",
    response_model=LibraryFolderValidationResponse,
)
async def validate_library_media_folder(
    library_guid: uuid.UUID,
    body: LibraryFolderValidationRequest,
    db: DatabaseSession,
    current_user=Depends(get_current_superuser),
):
    """Validate a candidate media folder before attaching it to a library."""
    service = LibraryService(db)
    library = await service.get_library(library_guid)
    if not library:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Library not found"
        )
    return await _validate_library_folder_path(service, library, body.path)


@router.post(
    "/{library_guid}/media-folders", response_model=LibraryMediaFoldersResponse
)
async def add_library_media_folder(
    library_guid: uuid.UUID,
    body: LibraryMediaFolderAdd,
    db: DatabaseSession,
    current_user=Depends(get_current_superuser),
):
    """Attach an additional media folder path to a library."""
    service = LibraryService(db)
    library = await service.get_library(library_guid)
    if not library:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Library not found"
        )

    new_path = str(Path(body.path).expanduser())
    if new_path == str(Path(library.path).expanduser()):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Folder is already the primary library path",
        )
    settings = _parse_library_settings(library.settings)
    raw_folders = settings.get("media_folders")
    folders = (
        [str(path) for path in raw_folders] if isinstance(raw_folders, list) else []
    )
    if new_path not in folders:
        folders.append(new_path)
    settings["media_folders"] = folders
    await service.replace_settings(library, settings)
    await ActivityLogService(db).create(
        ActivityLogCreate(
            event_type="library.media_folder_add",
            message=f"Added media folder to library {library.name}",
            entity_type="library",
            entity_guid=library.guid,
            extra_data=json.dumps({"path": new_path}, sort_keys=True),
        ),
        actor_guid=current_user.guid,
    )
    return await _media_folder_response(service, library)


@router.delete(
    "/{library_guid}/media-folders", response_model=LibraryMediaFoldersResponse
)
async def remove_library_media_folder(
    library_guid: uuid.UUID,
    path: str,
    db: DatabaseSession,
    current_user=Depends(get_current_superuser),
):
    """Detach an additional media folder path from a library."""
    service = LibraryService(db)
    library = await service.get_library(library_guid)
    if not library:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Library not found"
        )

    remove_path = str(Path(path).expanduser())
    if remove_path == str(Path(library.path).expanduser()):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot remove the primary library path",
        )
    settings = _parse_library_settings(library.settings)
    raw_folders = settings.get("media_folders")
    folders = (
        [str(item) for item in raw_folders] if isinstance(raw_folders, list) else []
    )
    if remove_path not in folders:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Media folder not found",
        )
    settings["media_folders"] = [folder for folder in folders if folder != remove_path]
    await service.replace_settings(library, settings)
    await ActivityLogService(db).create(
        ActivityLogCreate(
            event_type="library.media_folder_remove",
            message=f"Removed media folder from library {library.name}",
            entity_type="library",
            entity_guid=library.guid,
            extra_data=json.dumps({"path": remove_path}, sort_keys=True),
        ),
        actor_guid=current_user.guid,
    )
    return await _media_folder_response(service, library)


@router.get("/{library_guid}/options", response_model=LibraryOptions)
async def get_library_options(
    library_guid: uuid.UUID,
    db: DatabaseSession,
    current_user=Depends(get_current_superuser),
):
    """Return per-library metadata/image/subtitle/trickplay options."""
    service = LibraryService(db)
    library = await service.get_library(library_guid)
    if not library:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Library not found"
        )
    return _library_options_from_settings(library.settings)


@router.put("/{library_guid}/options", response_model=LibraryOptions)
async def update_library_options(
    library_guid: uuid.UUID,
    options: LibraryOptions,
    db: DatabaseSession,
    current_user=Depends(get_current_superuser),
):
    """Update per-library metadata/image/subtitle/trickplay options."""
    service = LibraryService(db)
    library = await service.get_library(library_guid)
    if not library:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Library not found"
        )

    settings = _parse_library_settings(library.settings)
    settings["options"] = options.model_dump()
    await service.replace_settings(library, settings)
    return _library_options_from_settings(library.settings)


async def _run_library_scan(
    library_guid: uuid.UUID,
    body: LibraryScanRequest,
    db: DatabaseSession,
    current_user,
    *,
    event_type: str,
    status_value: str,
) -> LibraryScanResponse:
    service = LibraryService(db)
    library = await service.get_library(library_guid)
    if not library:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Library not found"
        )

    try:
        discovered, result = await service.scan_library_with_result(library_guid)
    except LibraryScanIncompleteError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc

    await ActivityLogService(db).create(
        ActivityLogCreate(
            event_type=event_type,
            message=f"{status_value.title()} library {library.name}; discovered {result.discovered} files",
            entity_type="library",
            entity_guid=library.guid,
            extra_data=json.dumps(
                {
                    "library_type": library.type,
                    "path": library.path,
                    "discovered_count": result.discovered,
                    "added_count": result.added,
                    "updated_count": result.updated,
                    "removed_count": result.removed,
                    "skipped_count": result.skipped,
                    "status": status_value,
                },
                sort_keys=True,
            ),
        ),
        actor_guid=current_user.guid,
    )
    from streamarr.modules.media.tasks import probe_media_file
    from streamarr.modules.metadata.tasks import (
        download_missing_subtitles,
        identify_scanned_media,
        refresh_media_item_metadata,
    )
    from streamarr.modules.search.jobs.search_index import reindex_media_item

    queued = await dispatch_post_scan(
        library,
        result,
        PostScanEnqueuers(
            probe=probe_media_file.kiq,
            identify=identify_scanned_media.kiq,
            metadata=refresh_media_item_metadata.kiq,
            subtitles=download_missing_subtitles.kiq,
            search_index=reindex_media_item.kiq,
        ),
    )
    probes_queued = queued["probes"]

    return LibraryScanResponse(
        library_guid=library.guid,
        status=status_value,
        discovered_count=result.discovered,
        added_count=result.added,
        updated_count=result.updated,
        removed_count=result.removed,
        skipped_count=result.skipped,
        probes_queued=probes_queued,
        files=discovered[: body.max_files] if body.include_files else [],
    )


@router.post("/{library_guid}/scan", response_model=LibraryScanResponse)
async def scan_library(
    library_guid: uuid.UUID,
    db: DatabaseSession,
    body: LibraryScanRequest | None = None,
    current_user=Depends(get_current_superuser),
):
    """Scan one library path with its registered plugin. Superuser only."""
    return await _run_library_scan(
        library_guid,
        body or LibraryScanRequest(),
        db,
        current_user,
        event_type="library.scan",
        status_value="scanned",
    )


@router.post("/{library_guid}/refresh", response_model=LibraryScanResponse)
async def refresh_library(
    library_guid: uuid.UUID,
    db: DatabaseSession,
    body: LibraryScanRequest | None = None,
    current_user=Depends(get_current_superuser),
):
    """Refresh one library by rescanning its path. Superuser only."""
    return await _run_library_scan(
        library_guid,
        body or LibraryScanRequest(),
        db,
        current_user,
        event_type="library.refresh",
        status_value="refreshed",
    )


@router.get("/{library_guid}", response_model=LibraryRead)
async def get_library(
    library_guid: uuid.UUID,
    db: DatabaseSession,
    current_user=Depends(get_current_user),
):
    """Get a specific library by GUID."""
    service = LibraryService(db)
    library = await service.get_library(library_guid)

    if not library:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Library not found"
        )

    # Mask filesystem path/settings for non-admins, mirroring list_libraries.
    is_admin = getattr(current_user, "is_superuser", False)
    return LibraryRead(**service.serialize_library(library, is_admin=is_admin))


@router.put("/{library_guid}", response_model=LibraryRead)
async def update_library(
    library_guid: uuid.UUID,
    library_data: LibraryUpdate,
    db: DatabaseSession,
    current_user=Depends(get_current_superuser),
):
    """
    Update a library.

    Requires superuser privileges.
    """
    service = LibraryService(db)

    try:
        library = await service.update_library(
            library_guid=library_guid,
            name=library_data.name,
            path=library_data.path,
            enabled=library_data.enabled,
            settings=library_data.settings,
            description=library_data.description,
        )

        if not library:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Library not found"
            )

        # Updater is a superuser, so no masking applies.
        return LibraryRead(**service.serialize_library(library, is_admin=True))
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.delete(
    "/{library_guid}", status_code=status.HTTP_204_NO_CONTENT, deprecated=True
)
async def delete_library(
    library_guid: uuid.UUID,
    db: DatabaseSession,
    current_user=Depends(get_current_superuser),
):
    """
    Delete a library.

    Requires superuser privileges.
    """
    service = LibraryService(db)
    success = await service.delete_library(library_guid)

    if not success:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Library not found"
        )
