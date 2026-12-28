"""Public settings and write-only credentials for an OpenAI-compatible endpoint."""

from typing import Literal

import httpx
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    field_validator,
    model_validator,
)

from streamarr.shared.media_languages import metadata_language

Feature = Literal["translation", "installation"]

DEFAULT_TRANSLATION = (
    "Translate the description faithfully. Preserve proper names and paragraph breaks."
)
DEFAULT_INSTALLATION = "Choose one safe setup step. Prefer optional components already selected by the administrator. Ask for help if unsure."


class Options(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    enabled: bool = False
    model: str = Field(default="", max_length=200, pattern=r"^[a-zA-Z0-9._:/@+-]*$")
    prompt: str = Field(min_length=1, max_length=4000)
    timeout_seconds: int = Field(default=30, ge=2, le=90)
    max_tokens: int = Field(default=1024, ge=64, le=4096)

    @model_validator(mode="after")
    def require_model(self):
        if self.enabled and not self.model:
            raise ValueError("Select a model first")
        return self


class TranslationOptions(Options):
    prompt: str = Field(default=DEFAULT_TRANSLATION, min_length=1, max_length=4000)
    languages: list[str] = Field(
        default_factory=lambda: ["de"], min_length=1, max_length=10
    )

    @field_validator("languages")
    @classmethod
    def normalize_languages(cls, values):
        codes = [metadata_language(value) for value in values]
        if not all(codes):
            raise ValueError("Expected language codes")
        return list(dict.fromkeys(codes))


class InstallationOptions(Options):
    prompt: str = Field(default=DEFAULT_INSTALLATION, min_length=1, max_length=4000)
    share_screenshots: bool = False
    automatic: bool = False
    max_steps: int = Field(default=12, ge=1, le=40)
    max_minutes: int = Field(default=30, ge=1, le=180)

    @model_validator(mode="after")
    def require_consent(self):
        if self.enabled and self.automatic and not self.share_screenshots:
            raise ValueError("Automatic setup requires screenshot consent")
        return self


class AssistantConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    endpoint: str = Field(default="", max_length=512)
    translation: TranslationOptions = Field(default_factory=TranslationOptions)
    installation: InstallationOptions = Field(default_factory=InstallationOptions)

    @field_validator("endpoint")
    @classmethod
    def endpoint_url(cls, value):
        if not value.strip():
            return ""
        if any(c.isspace() or c in "?#@\\\\" for c in value) or "%" in value:
            raise ValueError("Use an HTTPS base URL without parameters or credentials")
        try:
            url = httpx.URL(value)
        except httpx.InvalidURL:
            raise ValueError("Invalid service address") from None
        if (
            url.scheme != "https"
            or not url.host
            or url.userinfo
            or url.query
            or url.fragment
        ):
            raise ValueError("Use an HTTPS base URL without parameters or credentials")
        return str(url).rstrip("/")

    @model_validator(mode="after")
    def connection_required(self):
        if (
            self.translation.enabled or self.installation.enabled
        ) and not self.endpoint:
            raise ValueError("Configure the assistant endpoint first")
        return self


class AssistantWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(default=0, ge=0)
    config: AssistantConfig
    secret: SecretStr | None = Field(None, max_length=4096)
    clear_secret: bool = False


class AssistantTest(AssistantWrite):
    feature: Feature | None = None
    sample: str = Field(
        default="A traveller returns home after a long journey.",
        min_length=1,
        max_length=1500,
    )
    language: str = Field(default="de", pattern=r"^[a-z]{2,3}$")
