import uuid
from datetime import datetime
from typing import Literal, get_args

from pydantic import field_validator

from streamarr.shared.schemas import BaseSchema

DownloaderType = Literal["sabnzbd", "deluge", "torrent_downloader", "usenet_downloader"]
DOWNLOADER_TYPES = get_args(DownloaderType)


class _DownloaderCommon(BaseSchema):
    """Fields shared by every downloader schema, excluding the secret api_key."""

    host: str
    ssl: bool = False
    verify_ssl: bool = True
    type: DownloaderType
    label: str

    @field_validator("type", mode="before")
    @classmethod
    def normalize_type(cls, value):
        return value.lower() if isinstance(value, str) else value


class DownloaderCreate(_DownloaderCommon):
    api_key: str | None = None


class DownloaderUpdate(_DownloaderCommon):
    # Optional: empty / missing means "keep the existing value".
    api_key: str | None = None


class DownloaderRead(_DownloaderCommon):
    guid: uuid.UUID
    created_at: datetime
    updated_at: datetime
    api_key_configured: bool = False
