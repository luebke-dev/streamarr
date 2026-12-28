"""Media request and response models."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from streamarr.modules.media.schemas.media import MediaExternalLinkRead

ImageType = Literal["poster", "backdrop"]
ImageFormat = Literal["jpg", "jpeg", "png", "webp", "avif"]


class MediaImagesResponse(BaseModel):
    poster_path: str | None
    backdrop_path: str | None


class MediaImageUpdate(BaseModel):
    path: str | None = Field(
        None,
        description="Image URL or stored asset path. Null clears the image.",
        max_length=2048,
    )


class MediaImagesUpdate(BaseModel):
    poster_path: str | None = Field(default=None, max_length=2048)
    backdrop_path: str | None = Field(default=None, max_length=2048)


class MediaImageUpload(BaseModel):
    file_name: str | None = Field(default=None, max_length=255)
    content_type: str = Field(max_length=100)
    content_base64: str = Field(min_length=1)


class MediaImageUploadResponse(MediaImagesResponse):
    stored_path: str
    content_type: str
    size_bytes: int


class RemoteImageResult(BaseModel):
    provider: str
    provider_id: str
    image_type: ImageType
    url: str
    thumbnail_url: str | None = None
    width: int | None = None
    height: int | None = None
    language: str | None = None
    score: float | None = None


class RemoteImageSearchResponse(BaseModel):
    items: list[RemoteImageResult]
    total: int


class MediaExternalLinksResponse(BaseModel):
    items: list[MediaExternalLinkRead]
    total: int


class MediaImageTransformResponse(BaseModel):
    image_type: ImageType
    source_url: str
    transformed_url: str
    width: int | None = None
    height: int | None = None
    max_width: int | None = None
    max_height: int | None = None
    quality: int | None = None
    format: ImageFormat | None = None
    fill_width: int | None = None
    fill_height: int | None = None


class RemoteImageSelect(BaseModel):
    provider: str = Field(min_length=1, max_length=100)
    provider_id: str = Field(min_length=1, max_length=255)


class MetadataIdentifyResult(BaseModel):
    provider: str
    provider_id: str
    title: str
    original_title: str | None = None
    description: str | None = None
    tagline: str | None = None
    release_date: datetime | None = None
    poster_path: str | None = None
    backdrop_path: str | None = None
    score: float | None = None
    platforms: list[str] = Field(default_factory=list)


class MetadataIdentifyResponse(BaseModel):
    items: list[MetadataIdentifyResult]
    total: int


class MetadataIdentifyApply(BaseModel):
    provider: str = Field(min_length=1, max_length=100)
    provider_id: str = Field(min_length=1, max_length=255)


class TrailerInput(BaseModel):
    id: str
    type: Literal["trailer", "teaser", "clip"] = "trailer"
    cut: str | None = Field(default=None, max_length=128)
    name: str
    url: str
    provider: str = "metadata"
    provider_id: str | None = None
    site: str | None = None
    language: str | None = None
    official: bool | None = None
    published_at: datetime | None = None


class MediaTrailer(TrailerInput):
    """Public trailer metadata. Transfer identifiers stay server-side."""


class MediaTrailersResponse(BaseModel):
    items: list[MediaTrailer]
    total: int
    playback: Literal["ready", "preparing", "on_demand"] | None = None


class MediaTrailersUpdate(BaseModel):
    items: list[TrailerInput] = Field(default_factory=list, max_length=50)


class ManualMetadataUpdate(BaseModel):
    title: str | None = Field(default=None, max_length=500)
    original_title: str | None = Field(default=None, max_length=500)
    description: str | None = None
    tagline: str | None = Field(default=None, max_length=500)
    release_date: datetime | None = None
    content_rating: str | None = Field(default=None, max_length=64)
    min_age: int | None = Field(default=None, ge=0, le=21, strict=True)
    sequence_number: int | None = None
    poster_path: str | None = Field(default=None, max_length=2048)
    backdrop_path: str | None = Field(default=None, max_length=2048)
    custom_metadata: dict | None = None
