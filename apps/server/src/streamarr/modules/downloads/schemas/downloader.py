import uuid
from datetime import datetime
from typing import Literal, get_args

from pydantic import field_validator

from streamarr.shared.schemas import BaseSchema

DownloaderType = Literal["usenet_downloader", "torrent_downloader"]
DOWNLOADER_TYPES = get_args(DownloaderType)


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


class DownloaderRead(DownloaderConfig):
    guid: uuid.UUID
    created_at: datetime
    updated_at: datetime
