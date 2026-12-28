import ipaddress
import uuid
from datetime import datetime
from typing import Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from streamarr.shared.schemas import BaseSchema

DownloaderType = Literal["usenet_downloader", "torrent_downloader", "ytdlp_downloader"]
DOWNLOADER_TYPES = get_args(DownloaderType)
YTDLP_ENDPOINT = "http://ytdlp-downloader:3000"


class DownloaderConfig(BaseSchema):
    """A Streamarr service authenticates requests with the deployment signing key."""

    host: str
    ssl: bool = False
    verify_ssl: bool = True
    type: DownloaderType
    label: str

    @field_validator("type", mode="before")
    @classmethod
    def normalize_type(cls, value):
        return value.lower() if isinstance(value, str) else value

    @model_validator(mode="after")
    def fixed_extractor(self):
        if self.type == "ytdlp_downloader" and (
            self.host != YTDLP_ENDPOINT or self.ssl or not self.verify_ssl
        ):
            raise ValueError("YouTube requires the bundled yt-dlp downloader")
        return self


class DownloaderRead(DownloaderConfig):
    guid: uuid.UUID
    created_at: datetime
    updated_at: datetime


DownloaderProfile = Literal["usenet", "torrent", "ytdlp"]


class WireGuardStatus(BaseModel):
    model_config = ConfigDict(strict=True)

    exit_ip: str | None = None
    checking_exit: bool = False
    enabled: bool
    configured: bool
    state: Literal["direct", "connecting", "connected", "offline", "blocked"]
    endpoint: str | None = None
    last_handshake_at: int | None = None
    sent_bytes: int = Field(ge=0)
    received_bytes: int = Field(ge=0)
    # Opaque comparison value used only between the coordinator and services.
    device_id: str | None = Field(
        default=None, exclude=True, pattern=r"^[a-zA-Z0-9_-]{43}$"
    )

    @field_validator("endpoint")
    @classmethod
    def endpoint_is_ip(cls, value: str | None) -> str | None:
        if value is None:
            return None
        raw, _, port = value.rpartition(":")
        ip = ipaddress.ip_address(raw.removeprefix("[").removesuffix("]"))
        if "%" in raw or not 1 <= int(port) <= 65535:
            raise ValueError("Invalid endpoint")
        return f"[{ip}]:{int(port)}" if ip.version == 6 else f"{ip}:{int(port)}"

    @model_validator(mode="after")
    def public_address(self):
        if not (self.enabled and self.configured and self.state == "connected"):
            self.exit_ip = None
            self.checking_exit = False
        elif self.exit_ip:
            # An invalid IP service response must not hide queue controls.
            try:
                address = ipaddress.ip_address(self.exit_ip)
            except ValueError:
                self.exit_ip = None
            else:
                self.exit_ip = (
                    str(address)
                    if (
                        address.is_global
                        and not address.is_multicast
                        and "%" not in self.exit_ip
                    )
                    else None
                )
        return self


class DownloaderCounts(BaseModel):
    model_config = ConfigDict(strict=True)
    queued: int = Field(ge=0)
    active: int = Field(ge=0)
    paused: int = Field(ge=0)
    seeding: int = Field(ge=0)
    completed: int = Field(ge=0)
    failed: int = Field(ge=0)
    cancelled: int = Field(ge=0)


class DownloaderStatus(BaseModel):
    """Allowlist the aggregate fields exposed to an administrator."""

    model_config = ConfigDict(strict=True)
    paused: bool
    speed_limit_kbps: int | None = Field(default=None, ge=0)
    counts: DownloaderCounts
    connections: int = Field(ge=0)
    wireguard: WireGuardStatus
