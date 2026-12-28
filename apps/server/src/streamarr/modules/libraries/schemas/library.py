"""Libraries request and response models."""

import json
import uuid
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

# ============================================================================
# LIBRARY CRUD MODELS
# ============================================================================


class LibraryCreate(BaseModel):
    """Request model for creating a library."""

    name: str
    type: str
    plugin_id: str
    path: str | None = None
    enabled: bool = True
    settings: dict | None = None
    description: str | None = None


class LibraryUpdate(BaseModel):
    """Request model for updating a library."""

    name: str | None = None
    plugin_id: str | None = None
    path: str | None = None
    enabled: bool | None = None
    settings: dict | None = None
    description: str | None = None


class LibraryRead(BaseModel):
    """Response model for a library."""

    guid: uuid.UUID
    name: str
    type: str  # Changed from LibraryType enum to str
    plugin_id: str
    path: str | None = None
    enabled: bool
    settings: dict | None = None
    description: str | None = None
    created_at: str
    updated_at: str

    model_config = ConfigDict(from_attributes=True)

    @field_validator("settings", mode="before")
    @classmethod
    def _coerce_settings(cls, value):
        if isinstance(value, str):
            try:
                parsed = json.loads(value)
            except json.JSONDecodeError:
                return None
            return parsed if isinstance(parsed, dict) else None
        return value


class LibraryUIConfig(BaseModel):
    """UI configuration for a library plugin."""

    library_icon: str
    item_icon: str
    play_button_icon: str
    play_button_label: str


class LibraryPhysicalPathResponse(BaseModel):
    """Physical storage path information for a library."""

    library_guid: uuid.UUID
    path: str
    exists: bool
    is_directory: bool


class LibraryFolderEntry(BaseModel):
    """One filesystem entry under a library path."""

    name: str
    relative_path: str
    path: str
    is_directory: bool
    size_bytes: int | None = None
    modified_at: str | None = None


class LibraryFolderResponse(BaseModel):
    """Folder listing under a library path."""

    library_guid: uuid.UUID
    root_path: str
    relative_path: str
    entries: list[LibraryFolderEntry]


class LibraryMediaFolder(BaseModel):
    """Configured media folder path for a library."""

    path: str
    exists: bool
    is_directory: bool
    primary: bool = False


class LibraryMediaFoldersResponse(BaseModel):
    """Configured media folders for a library."""

    library_guid: uuid.UUID
    folders: list[LibraryMediaFolder]
    total: int


class LibraryMediaFolderAdd(BaseModel):
    """Media folder to attach to a library."""

    path: str = Field(min_length=1, max_length=4096)


class LibraryFolderPolicy(BaseModel):
    """Per-library folder validation policy."""

    require_existing_paths: bool = True
    require_readable_paths: bool = True
    require_writable_paths: bool = False
    allow_nested_folders: bool = True
    excluded_folder_names: list[str] = Field(default_factory=list)
    allowed_file_extensions: list[str] = Field(default_factory=list)


class LibraryFolderValidationRequest(BaseModel):
    """Folder path to validate for library use."""

    path: str = Field(min_length=1, max_length=4096)


class LibraryFolderValidationResponse(BaseModel):
    """Validation result for a candidate library folder path."""

    library_guid: uuid.UUID
    path: str
    normalized_path: str
    exists: bool
    is_directory: bool
    is_readable: bool
    is_writable: bool
    parent_exists: bool
    parent_writable: bool
    is_duplicate: bool
    is_primary: bool
    is_valid: bool
    issues: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class LibraryPathMigrationRequest(BaseModel):
    """Primary library path migration request."""

    path: str = Field(min_length=1, max_length=4096)
    keep_existing_as_media_folder: bool = True
    validate_only: bool = False


class LibraryPathMigrationResponse(BaseModel):
    """Result of a primary library path migration or preview."""

    library_guid: uuid.UUID
    previous_path: str
    new_path: str
    migrated: bool
    validation: LibraryFolderValidationResponse
    media_folders: list[str] = Field(default_factory=list)


class LibraryOptions(BaseModel):
    """Per-library metadata/image/subtitle/trickplay options."""

    metadata_providers: list[str] = Field(default_factory=list)
    image_providers: list[str] = Field(default_factory=list)
    image_fetch_enabled: bool = True
    subtitle_download_enabled: bool = False
    subtitle_languages: list[str] = Field(default_factory=list)
    trickplay_enabled: bool = True
    custom: dict = Field(default_factory=dict)


class LibraryScanRequest(BaseModel):
    """Request body for library scan/refresh operations."""

    include_files: bool = False
    max_files: int = Field(default=50, ge=1, le=500)


class LibraryScanResponse(BaseModel):
    """Scan/refresh result for a library."""

    library_guid: uuid.UUID
    status: str
    discovered_count: int
    added_count: int = 0
    updated_count: int = 0
    removed_count: int = 0
    skipped_count: int = 0
    probes_queued: int = 0
    files: list[dict] = Field(default_factory=list)


# ============================================================================
# LIBRARY CONFIGURATION MODELS (per type)
# ============================================================================


class NamingVariable(BaseModel):
    """A single naming variable with description and example."""

    name: str
    description: str
    example: str


class NamingSchema(BaseModel):
    """Complete naming schema from plugin."""

    variables: list[NamingVariable]
    defaults: dict[str, str]
    options: dict[str, bool | str]


class NamingConfig(BaseModel):
    """Current naming configuration with schema."""

    model_config = ConfigDict(populate_by_name=True)

    naming_schema: NamingSchema = Field(alias="schema")
    current: dict[str, str | bool]


# Library Configuration Models
class FavoriteCleanupPolicy(BaseModel):
    """Zero days disables cleanup. Explicit consent is required for local imports."""

    model_config = ConfigDict(extra="forbid", strict=True)
    days: int = Field(default=0, ge=0, le=3650)
    include_manual: bool = False
    require_release: bool = True


class FavoriteOptimizationPolicy(BaseModel):
    """The library owns permanent file changes. Disabled until explicitly selected."""

    model_config = ConfigDict(extra="forbid", strict=True)
    enabled: bool = False
    video_codec: Literal["keep", "hevc", "av1", "h264"] = "hevc"
    max_resolution: Literal["original", "4k", "1080p", "720p"] = "original"
    audio_languages: list[str] = Field(default_factory=list, max_length=24)
    subtitle_mode: Literal["all", "languages", "none"] = "all"
    subtitle_languages: list[str] = Field(default_factory=list, max_length=24)
    minimum_savings: int = Field(default=15, ge=1, le=90)
    upgrade_optimized: bool = False
    restore_days: int = Field(default=14, ge=1, le=365)

    @field_validator("audio_languages", "subtitle_languages")
    @classmethod
    def validate_languages(cls, value: list[str]) -> list[str]:
        from streamarr.shared.media_languages import LANGUAGE_CODES

        if any(code not in LANGUAGE_CODES for code in value):
            raise ValueError("Choose supported audio languages")
        return sorted(set(value))

    @model_validator(mode="after")
    def require_subtitle_selection(self):
        if (
            self.enabled
            and self.subtitle_mode == "languages"
            and not self.subtitle_languages
        ):
            raise ValueError("Choose subtitle languages to keep")
        return self


class LibraryStorageConfig(BaseModel):
    favorite_cleanup: FavoriteCleanupPolicy = Field(
        default_factory=FavoriteCleanupPolicy
    )


class MovieLibraryConfig(LibraryStorageConfig):
    """Complete movie library configuration."""

    library_path: str
    enable_library: bool
    enable_on_demand_downloads: bool
    naming: NamingConfig
    allowed_languages: list[str] = []
    favorite_optimization: FavoriteOptimizationPolicy = Field(
        default_factory=FavoriteOptimizationPolicy
    )


class ShowLibraryConfig(LibraryStorageConfig):
    """Complete show library configuration."""

    library_path: str
    enable_library: bool
    enable_on_demand_downloads: bool
    enable_prefetch_downloads: bool
    hide_season_zero: bool
    naming: NamingConfig
    allowed_languages: list[str] = []
    favorite_optimization: FavoriteOptimizationPolicy = Field(
        default_factory=FavoriteOptimizationPolicy
    )


class SimpleLibraryConfig(LibraryStorageConfig):
    """Configuration for simple libraries."""

    library_path: str
    enable_library: bool
    enable_on_demand_downloads: bool
    naming: NamingConfig
    allowed_platforms: list[str] = Field(default_factory=list)
    allowed_launchers: list[str] = Field(default_factory=list)
    game_platforms: list[dict[str, str]] = Field(default_factory=list)


# Update Models
class LibraryStorageUpdate(BaseModel):
    favorite_cleanup: FavoriteCleanupPolicy | None = None
    library_path: str | None = None
    enable_library: bool | None = None

    @field_validator("library_path")
    @classmethod
    def validate_root(cls, value: str | None) -> str | None:
        if value is not None:
            path = Path(value)
            if (
                not path.is_absolute()
                or path.parent == path
                or ".." in path.parts
                or "\x00" in value
            ):
                raise ValueError("Expected an absolute library directory")
        return value


class MovieLibraryUpdate(LibraryStorageUpdate):
    """Update movie library configuration."""

    enable_on_demand_downloads: bool | None = None
    naming: dict[str, str | bool] | None = None
    allowed_languages: list[str] | None = None
    favorite_optimization: FavoriteOptimizationPolicy | None = None


class ShowLibraryUpdate(LibraryStorageUpdate):
    """Update show library configuration."""

    enable_on_demand_downloads: bool | None = None
    enable_prefetch_downloads: bool | None = None
    hide_season_zero: bool | None = None
    naming: dict[str, str | bool] | None = None
    allowed_languages: list[str] | None = None
    favorite_optimization: FavoriteOptimizationPolicy | None = None


class SimpleLibraryUpdate(LibraryStorageUpdate):
    """Update simple library configuration."""

    enable_on_demand_downloads: bool | None = None
    naming: dict[str, str | bool] | None = None
    allowed_platforms: list[str] | None = Field(default=None, max_length=128)
    allowed_launchers: list[str] | None = Field(default=None, max_length=64)


# Preview Models
class NamingPreviewResponse(BaseModel):
    """Preview of generated folder/file names."""

    folder: str | None = None
    season_folder: str | None = None
    file: str | None = None
    full_path: str | None = None
