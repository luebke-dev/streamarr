"""Metadata-only search and selection. Downloader URLs never enter the catalog."""

import re
from typing import Annotated, Literal
from urllib.parse import parse_qsl, urlsplit
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

_ID = re.compile(r"[A-Za-z0-9_-]{11}")
Kind = Literal["audio", "trailer"]


def source_id(value: str) -> str:
    value = value.strip()
    if _ID.fullmatch(value):
        return value
    if not value.isascii() or any(ord(char) < 33 for char in value):
        raise ValueError("Invalid source")
    url = urlsplit(value)
    if url.scheme != "https" or url.fragment:
        raise ValueError("Expected a single HTTPS video")
    if (
        url.netloc.lower() == "youtu.be"
        and not url.query
        and _ID.fullmatch(url.path[1:])
    ):
        return url.path[1:]
    if (
        url.netloc.lower()
        in {"www.youtube.com", "m.youtube.com", "youtube.com", "music.youtube.com"}
        and url.path == "/watch"
    ):
        query = parse_qsl(
            url.query, strict_parsing=True, keep_blank_values=True, max_num_fields=1
        )
        if len(query) == 1 and query[0][0] == "v" and _ID.fullmatch(query[0][1]):
            return query[0][1]
    raise ValueError("Use a single video ID or a clean watch URL")


ShortText = Annotated[str, Field(max_length=256, pattern=r"^[^\x00-\x1f\x7f]*$")]


class SourceMetadata(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    kind: Kind
    source_id: str = Field(pattern=r"^[A-Za-z0-9_-]{11}$")
    title: ShortText = Field(min_length=1)
    track: ShortText
    artist: ShortText
    album: ShortText
    audio_kbps: int = Field(ge=0, le=1536)
    channel: ShortText
    channel_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")
    duration_ms: int = Field(ge=1000, le=1_200_000)


class Inspection(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    metadata: SourceMetadata
    fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")


class SongHit(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    source_id: str = Field(pattern=r"^[A-Za-z0-9_-]{11}$")
    title: ShortText = Field(min_length=1)
    artist: ShortText = Field(min_length=1)
    album: ShortText
    duration_ms: int = Field(ge=1000, le=1_200_000)


class MusicSelection(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    hit: SongHit
    inspection: Inspection


class TrailerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_id: str = Field(pattern=r"^[A-Za-z0-9_-]{11}$")
    language: str | None = Field(default=None, max_length=35)
    cut: str | None = Field(default=None, max_length=128)
    type: Literal["trailer", "clip", "teaser"] = "trailer"


class Submission(BaseModel):
    guid: UUID
    status: str
