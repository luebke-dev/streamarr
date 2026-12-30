"""Pydantic schemas for Settings API."""

from typing import Literal

from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    field_validator,
    model_validator,
)

from streamarr.core.version import app_version
from streamarr.modules.libraries.schemas.library import LibraryPath
from streamarr.modules.transcoding.formats import VIDEO_SIZES, resolution_name
from streamarr.modules.users.schemas.library_rules import AccountRules
from streamarr.modules.users.schemas.user import UserPermissionOverride


# Subscription settings
class SubscriptionSettingsResponse(BaseModel):
    subscriptions_enabled: bool


class SubscriptionSettingsUpdate(BaseModel):
    subscriptions_enabled: bool | None = None


# Favorites settings
class FavoritesSettingsResponse(BaseModel):
    favorites_permanent: bool


class FavoritesSettingsUpdate(BaseModel):
    favorites_permanent: bool | None = None


class AutomationSettingsResponse(BaseModel):
    favorites_autodownload_enabled: bool
    upgrades_enabled: bool
    rss_sync_enabled: bool
    rss_min_interval_minutes: int
    upgrade_scan_batch_size: int
    max_concurrent_upgrade_downloads: int
    library_scan_interval_hours: int
    realtime_library_monitor: bool = True


class AutomationSettingsUpdate(BaseModel):
    favorites_autodownload_enabled: bool | None = None
    upgrades_enabled: bool | None = None
    rss_sync_enabled: bool | None = None
    rss_min_interval_minutes: int | None = None
    upgrade_scan_batch_size: int | None = None
    max_concurrent_upgrade_downloads: int | None = None
    library_scan_interval_hours: int | None = Field(default=None, ge=1, le=168)
    realtime_library_monitor: bool | None = None


# Friends settings
class FriendsSettingsResponse(BaseModel):
    friends_enabled: bool


class FriendsSettingsUpdate(BaseModel):
    friends_enabled: bool | None = None


# Invite settings
class InviteSettingsResponse(BaseModel):
    invites_enabled: bool


class InviteSettingsUpdate(BaseModel):
    invites_enabled: bool | None = None


class OIDCSettingsResponse(BaseModel):
    enabled: bool
    client_id: str | None
    client_secret_configured: bool
    server_metadata_url: str | None
    issuer: str | None
    authorization_endpoint: str | None
    token_endpoint: str | None
    userinfo_endpoint: str | None
    jwks_uri: str | None
    end_session_endpoint: str | None
    scopes: list[str]
    redirect_uri: str
    post_logout_redirect_uri: str
    claim_mapping: dict[str, str]
    auto_register_users: bool
    default_user_active: bool
    default_user_superuser: bool
    local_auth_enabled: bool
    open_registration: bool


class OIDCSettingsUpdate(BaseModel):
    enabled: bool | None = None
    client_id: str | None = None
    client_secret: str | None = None
    server_metadata_url: str | None = None
    issuer: str | None = None
    authorization_endpoint: str | None = None
    token_endpoint: str | None = None
    userinfo_endpoint: str | None = None
    jwks_uri: str | None = None
    end_session_endpoint: str | None = None
    scopes: list[str] | None = None
    redirect_uri: str | None = None
    post_logout_redirect_uri: str | None = None
    claim_mapping: dict[str, str] | None = None
    auto_register_users: bool | None = None
    default_user_active: bool | None = None
    default_user_superuser: bool | None = None
    local_auth_enabled: bool | None = None
    open_registration: StrictBool | None = None


# Transcoding settings
class TranscodingSettingsResponse(BaseModel):
    enabled: bool
    max_resolution: str
    ffmpeg_image: str | None
    allowed_video_codecs: list[str]
    allowed_audio_codecs: list[str]
    default_video_bitrate: str | None
    default_audio_bitrate: str
    default_crf: int
    hls_segment_duration: int
    thread_count: int
    max_concurrent_transcodes: int
    prefer_compatible_codecs: bool
    #: Budget for cached seek-bar thumbnails, in GB. 0 = unlimited.
    trickplay_cache_max_gb: float


class TranscodingOptions(BaseModel, extra="forbid"):
    """Bounds shared by global playback defaults and individual host policies."""

    max_resolution: str | None = None
    allowed_video_codecs: list[Literal["h264", "h265", "av1", "vp9"]] | None = None
    allowed_audio_codecs: list[Literal["aac", "opus", "mp3"]] | None = None
    thread_count: int | None = Field(default=None, ge=0, le=128, strict=True)
    default_crf: int | None = Field(default=None, ge=0, le=51, strict=True)
    hls_segment_duration: int | None = Field(default=None, ge=2, le=60, strict=True)
    # Coordinator only accepts the LinuxServer image for isolated transcodes.
    ffmpeg_image: str | None = Field(
        default=None,
        max_length=255,
        pattern=r"^lscr\.io/linuxserver/ffmpeg(:[A-Za-z0-9_][A-Za-z0-9_.-]{0,127})?(@sha256:[0-9a-f]{64})?$",
    )

    @field_validator("ffmpeg_image")
    @classmethod
    def valid_image(cls, image: str | None) -> str | None:
        if image and ".." in image:
            raise ValueError("Invalid FFmpeg tag")
        return image

    @field_validator("max_resolution")
    @classmethod
    def known_size(cls, value):
        if value is None:
            return None
        name = resolution_name(value)
        if name not in VIDEO_SIZES:
            raise ValueError("Unknown transcoding resolution")
        return name

    @field_validator("allowed_video_codecs", "allowed_audio_codecs")
    @classmethod
    def unique_codecs(cls, value):
        if value is not None and len(value) != len(set(value)):
            raise ValueError("Duplicate codec")
        return value


class TranscodingSettingsUpdate(TranscodingOptions):
    enabled: bool | None = None
    default_video_bitrate: str | None = None
    default_audio_bitrate: str | None = None
    max_concurrent_transcodes: int | None = Field(default=None, ge=0, strict=True)
    prefer_compatible_codecs: bool | None = None
    trickplay_cache_max_gb: float | None = Field(default=None, ge=0, le=1000)


# Subtitle settings
class SubtitleSettingsResponse(BaseModel):
    fallback_font_family: str
    fallback_font_path: str | None
    fallback_font_enabled: bool
    subtitle_providers: list[str]
    subtitle_provider_urls: dict[str, str] = {}
    subtitle_provider_api_key_configured: dict[str, bool] = {}


class SubtitleSettingsUpdate(BaseModel):
    fallback_font_family: str | None = None
    fallback_font_path: str | None = None
    fallback_font_enabled: bool | None = None
    subtitle_providers: list[str] | None = None
    subtitle_provider_urls: dict[str, str] | None = None
    subtitle_provider_api_keys: dict[str, str] | None = None


# Lyrics settings
class LyricsSettingsResponse(BaseModel):
    lyrics_providers: list[str]
    lyrics_provider_urls: dict[str, str] = {}
    lyrics_provider_api_key_configured: dict[str, bool] = {}


class LyricsSettingsUpdate(BaseModel):
    lyrics_providers: list[str] | None = None
    lyrics_provider_urls: dict[str, str] | None = None
    lyrics_provider_api_keys: dict[str, str] | None = None


# System settings
class DesktopUpdatePolicy(BaseModel):
    # Raise this floor only when a release breaks the desktop protocol.
    minimum: str = "2026.12.0-beta.2"
    recommended: str = Field(default_factory=app_version)


class SystemSettingsResponse(BaseModel):
    site_name: str
    locale: str
    app_url: str = ""
    desktop_update: DesktopUpdatePolicy = Field(default_factory=DesktopUpdatePolicy)


class SystemSettingsUpdate(BaseModel):
    site_name: str | None = None
    locale: str | None = None
    app_url: str | None = None


# Network settings
class NetworkSettingsResponse(BaseModel):
    public_hostname: str | None
    bind_host: str
    bind_port: int
    enable_https: bool
    ssl_certificate_path: str | None
    ssl_key_path: str | None
    remote_access_enabled: bool


class NetworkRuntimeResponse(NetworkSettingsResponse):
    source: str
    ssl_files_present: bool
    restart_required: bool
    public_base_url: str | None
    internal_base_url: str
    reverse_proxy_env: dict[str, str]


class NetworkSettingsUpdate(BaseModel):
    public_hostname: str | None = None
    bind_host: str | None = None
    bind_port: int | None = None
    enable_https: bool | None = None
    ssl_certificate_path: str | None = None
    ssl_key_path: str | None = None
    remote_access_enabled: bool | None = None


# Storage settings
class StorageSettingsResponse(BaseModel):
    temp_max_age_hours: float
    temp_max_size_gb: float | None
    download_record_max_age_days: int
    cleanup_orphaned_files: bool
    cleanup_duplicates: bool
    cleanup_interval_hours: int


class StorageSettingsUpdate(BaseModel):
    temp_max_age_hours: float | None = None
    temp_max_size_gb: float | None = None
    download_record_max_age_days: int | None = None
    cleanup_orphaned_files: bool | None = None
    cleanup_duplicates: bool | None = None
    cleanup_interval_hours: int | None = None


class DiskUsageResponse(BaseModel):
    path: str
    total: int
    used: int
    free: int
    usage_percent: float
    directory_size: int = 0


class StorageOverviewResponse(BaseModel):
    cache: DiskUsageResponse | None = None
    temp: DiskUsageResponse
    downloads: DiskUsageResponse
    libraries: dict[str, DiskUsageResponse]


# Libraries enabled settings
class LibrariesEnabledUpdate(BaseModel):
    """Update which libraries are enabled."""

    movies: bool | None = None
    shows: bool | None = None
    music: bool | None = None
    games: bool | None = None
    books: bool | None = None
    audiobooks: bool | None = None


# Naming settings
class NamingSettingsUpdate(BaseModel):
    """Update naming settings for a library type."""

    folder_template: str | None = None
    file_template: str | None = None
    season_folder_template: str | None = None
    folder: str | None = None
    file: str | None = None
    series_folder: str | None = None
    season_folder: str | None = None
    episode_file: str | None = None
    author_folder: str | None = None
    book_file: str | None = None
    replace_illegal_characters: bool | None = None
    colon_replacement: str | None = None
    multi_episode_style: str | None = None


# Library settings (generic)
class LibrarySettingsUpdate(BaseModel):
    """Update settings for a library type."""

    enabled: bool | None = Field(
        default=None, validation_alias=AliasChoices("enabled", "enable_library")
    )
    library_path: LibraryPath | None = None
    enable_on_demand_downloads: bool | None = None
    enable_prefetch_downloads: bool | None = None


class PermissionSettingsResponse(AccountRules):
    """Global permission defaults (caps)."""

    allowed_libraries: list[str]
    max_concurrent_streams: int
    max_game_streams: int
    mcp_enabled: bool
    favorites_permanent: bool
    remote_access_enabled: bool
    game_launchers_enabled: bool
    request_access: bool
    request_time: bool
    request_outside_hours: bool
    party_join: bool
    party_create: bool
    party_control: bool
    max_video_quality: str
    max_audio_quality: str
    max_concurrent_transcodings: int
    offline_download_limit: int | None
    offline_download_period_minutes: int
    prefetch_limit: int | None
    prefetch_period_minutes: int
    on_demand_fetch_limit: int | None
    on_demand_fetch_period_minutes: int
    indexer_api_requests_limit: int | None
    indexer_api_requests_period_minutes: int
    indexer_downloads_limit: int | None
    indexer_downloads_period_minutes: int
    playback_limit: int | None
    playback_period_minutes: int


class PermissionSettingsUpdate(UserPermissionOverride):
    """Update just the supplied caps. Only optional controls can be cleared."""

    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="after")
    def validate_changes(self):
        games = (self.library_rules or {}).get("games")
        if games and games.platforms is not None:
            raise ValueError("Choose the server's platforms in the Games library")
        for key in self.model_fields_set:
            if key.endswith("_limit") or key in {
                "access_schedules",
                "parental_max_age",
                "library_rules",
            }:
                continue
            if getattr(self, key) is None:
                raise ValueError(f"{key} cannot be cleared")
        return self
