import json
import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, EmailStr, Field, TypeAdapter, field_validator

from streamarr.shared.schemas import BaseSchema


class UserBase(BaseSchema):
    first_name: str
    last_name: str
    email: EmailStr
    is_active: bool = True
    is_superuser: bool = False


class UserCreate(UserBase):
    password: str | None = None

    @field_validator("password")
    @classmethod
    def validate_password(cls, v):
        if v is None:
            return v

        from streamarr.modules.auth.security.password import validate_password_strength

        validate_password_strength(v)
        return v


class UserUpdate(BaseSchema):
    # Omit to keep the picture, send null to switch to initials. Clients send
    # a thumbnail only. Never accept a URL to be fetched by other clients.
    avatar: str | None = Field(default=None, max_length=262144, repr=False)
    first_name: str | None = None
    last_name: str | None = None
    email: EmailStr | None = None
    preferred_username: str | None = None
    is_active: bool | None = None
    is_superuser: bool | None = None
    ui_language: str | None = None
    audio_languages: list[str] | None = None
    subtitle_language: str | None = None


class UserRead(UserBase):
    guid: uuid.UUID
    created_at: datetime
    updated_at: datetime
    oidc_sub: str | None = None
    oidc_provider: str | None = None
    preferred_username: str | None = None
    picture: str | None = None
    locale: str | None = None
    groups: str | None = None
    last_login: datetime | None = None
    ui_language: str | None = None
    audio_languages: list[str] | None = None
    subtitle_language: str | None = None


class UserAccountRead(UserRead):
    """Private detail for the account holder and administrators only."""

    parental_max_age: int | None = None


class UserLanguageSettings(BaseSchema):
    """Schema for user language preferences"""

    ui_language: str | None = None  # e.g., 'en-US', 'de-DE'
    audio_language: str | None = None  # Legacy single-language preference
    audio_languages: list[str] = ["en"]  # Ordered list of preferred audio languages
    subtitle_language: str | None = None  # None = disabled


class UserCodecSettings(BaseSchema):
    """Schema for user codec compatibility preferences used in release scoring."""

    supported_video_codecs: list[str] = []  # e.g., ['h264', 'h265', 'av1']
    supported_audio_codecs: list[str] = []  # e.g., ['aac', 'ac3', 'eac3']
    codec_match_bonus: int = 0  # Score bonus when codec is supported
    codec_mismatch_penalty: int = 0  # Score penalty when codec is NOT supported


class UserPlaybackPreferences(BaseSchema):
    """Account-wide playback preferences for videos and music."""

    skip_intro_mode: Literal["button", "auto", "disabled"] = "button"
    skip_outro_mode: Literal["button", "auto", "disabled"] = "button"
    skip_credits_mode: Literal["button", "auto", "disabled"] = "button"
    music_gapless: bool = True
    music_crossfade_seconds: int = Field(default=0, ge=0, le=12, strict=True)
    music_replaygain: Literal["off", "track", "album"] = "off"
    music_autoplay: bool = False


class UserParentalControl(BaseSchema):
    """An administrator sets a maximum age or explicitly clears it with null."""

    parental_max_age: int | None = Field(ge=0, le=21, strict=True)


class UserGamingPreferences(BaseSchema):
    """Schema for per-user Coordinator/GOW streaming settings.

    `keyboard_layout` is an XKB layout string (e.g. "de", "us", "gb") passed
    into the container as `XKB_DEFAULT_LAYOUT`. `mouse_speed` is a float
    multiplier (1.0 = default) that Wolf/GOW applies as a pointer-acceleration
    factor when the session is launched.
    """

    keyboard_layout: str = "us"
    mouse_speed: float = Field(1.0, ge=0.1, le=5.0)

    # Acknowledging a warning never grants permission to use a launcher.
    launcher_acknowledgements: list[str] = Field(default_factory=list, max_length=32)

    @field_validator("launcher_acknowledgements")
    @classmethod
    def validate_launcher_acknowledgements(cls, values: list[str]) -> list[str]:
        from streamarr.integrations.launchers.catalog import BY_KEY

        if any(key not in BY_KEY for key in values):
            raise ValueError("Unknown launcher")
        return sorted(set(values))

    # Controller (gamepad) settings for retro/libretro streaming sessions.
    # ``analog_deadzone`` maps to RetroArch ``input_analog_deadzone``.
    # ``dpad_mode`` maps the D-pad to an analog stick (or leaves it as the
    # D-pad) via ``input_playerN_analog_dpad_mode``:
    #   "dpad" = D-pad, "left_analog" = D-pad acts as left stick, "right_analog".
    analog_deadzone: float = Field(0.15, ge=0.0, le=0.5)
    dpad_mode: str = "dpad"

    controller_profiles: dict[str, dict[str, Any]] | None = None

    @field_validator("controller_profiles")
    @classmethod
    def validate_controller_profiles(cls, profiles):
        if profiles is not None and (
            len(profiles) > 250 or len(json.dumps(profiles)) > 512_000
        ):
            raise ValueError("Too many controller layouts")
        return profiles

    @field_validator("dpad_mode")
    @classmethod
    def _validate_dpad_mode(cls, v: str) -> str:
        allowed = {"dpad", "left_analog", "right_analog"}
        return v if v in allowed else "dpad"


class UserDisplayPreferences(BaseSchema):
    """Schema for per-client display preferences."""

    preference_id: str = Field("default", min_length=1, max_length=120)
    client: str = Field("web", min_length=1, max_length=80)
    view_type: str = Field("poster", min_length=1, max_length=80)
    sort_by: str | None = Field("name", max_length=120)
    sort_order: Literal["ascending", "descending"] = "ascending"
    index_by: str | None = Field(None, max_length=120)
    remember_indexing: bool = False
    show_backdrops: bool = True
    show_sidebar: bool = True
    enable_theme_songs: bool = False
    enable_theme_videos: bool = False
    chromecast_version: str | None = Field(None, max_length=80)
    custom: dict[str, Any] = Field(default_factory=dict)


class UserAccessSchedule(BaseModel):
    """Allowed access window for a day of week."""

    day_of_week: Literal[
        "monday",
        "tuesday",
        "wednesday",
        "thursday",
        "friday",
        "saturday",
        "sunday",
    ]
    start_hour: int = Field(0, ge=0, le=23)
    end_hour: int = Field(24, ge=1, le=24)


class UserPermissionOverride(BaseModel):
    """Schema for setting per-user permission overrides (admin only). None = inherit."""

    allowed_libraries: list[str] | None = None
    max_concurrent_streams: int | None = Field(None, ge=0)
    max_game_streams: int | None = Field(None, ge=0)
    # Stores can expose titles outside the catalog. Only a deliberate grant
    # from an administrator can enable them on a regular account.
    game_launchers_enabled: bool = False
    max_video_quality: Literal["sd", "hd", "fhd", "uhd"] | None = None
    max_audio_quality: Literal["lossy", "lossless"] | None = None
    max_concurrent_transcodings: int | None = Field(None, ge=0)
    offline_download_limit: int | None = None
    offline_download_period_minutes: int | None = None
    prefetch_limit: int | None = None
    prefetch_period_minutes: int | None = None
    on_demand_fetch_limit: int | None = None
    on_demand_fetch_period_minutes: int | None = None
    indexer_api_requests_limit: int | None = None
    indexer_api_requests_period_minutes: int | None = None
    indexer_downloads_limit: int | None = None
    indexer_downloads_period_minutes: int | None = None
    playback_limit: int | None = None
    playback_period_minutes: int | None = None
    favorites_permanent: bool | None = None
    remote_access_enabled: bool | None = None
    mcp_enabled: bool | None = None
    access_schedules: list[UserAccessSchedule] | None = None


class UserLibraryAccessRead(BaseModel):
    """Concrete library access decision for a user."""

    library_guid: uuid.UUID
    library_name: str
    library_type: str
    permission_key: str
    enabled: bool
    allowed: bool


class UserLibraryAccessResponse(BaseModel):
    """Per-library access map for a user."""

    user_id: uuid.UUID
    items: list[UserLibraryAccessRead]
    total: int


class LocalLoginRequest(BaseModel):
    """The existing email field also accepts an unambiguous username."""

    email: str = Field(min_length=1, max_length=320)
    password: str
    device_id: str | None = None
    device_info: dict | None = None

    @field_validator("email")
    @classmethod
    def validate_login_name(cls, value: str) -> str:
        value = value.strip()
        if "@" in value:
            return TypeAdapter(EmailStr).validate_python(value)
        if not value or not value.isprintable():
            raise ValueError("Invalid login name")
        return value
