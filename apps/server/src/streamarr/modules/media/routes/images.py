import asyncio
import base64
import binascii
import json
import logging
import uuid
from contextlib import nullcontext
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response

from streamarr.api.dependencies import (
    CurrentSuperuser,
    CurrentUser,
    DatabaseSession,
    UserPermissionsDep,
)
from streamarr.infrastructure.cache.control import clear_rendered_layout_cache
from streamarr.infrastructure.http.client_ip import real_client_ip
from streamarr.infrastructure.http.rate_limiter import check_and_record
from streamarr.infrastructure.observability.metrics import record_artwork_cache_event
from streamarr.modules.admin.schemas.activity_log import ActivityLogCreate
from streamarr.modules.admin.services.activity_log import ActivityLogService
from streamarr.modules.artwork.routes._media_artwork import (
    _append_image_transform_query,
    _artwork_cache_enabled,
    _artwork_cache_key,
    _artwork_headers,
    _artwork_storage_root,
    _validate_artwork_proxy_url,
)
from streamarr.modules.artwork.services import image_cache
from streamarr.modules.artwork.services.artwork import (
    apply_image_transform as _apply_image_transform,
)
from streamarr.modules.artwork.services.artwork import (
    image_media_type_for_pil_format as _image_media_type_for_pil_format,
)
from streamarr.modules.artwork.services.artwork import (
    pil_format_for_image_format as _pil_format_for_image_format,
)
from streamarr.modules.artwork.services.artwork import (
    serialize_transformed_image as _serialize_transformed_image,
)
from streamarr.modules.artwork.services.artwork import (
    transform_image_bytes as _transform_image_bytes,
)
from streamarr.modules.artwork.services.image_cache import (
    artwork_cache_path as _artwork_cache_path,
)
from streamarr.modules.artwork.services.image_cache import (
    artwork_lock as _artwork_lock,
)
from streamarr.modules.artwork.services.image_cache import (
    cached_artwork as _cached_artwork,
)
from streamarr.modules.artwork.services.image_cache import (
    is_provider_artwork,
)
from streamarr.modules.artwork.services.image_cache import (
    write_artwork_cache_file as _write_artwork_cache_file,
)
from streamarr.modules.libraries.services.library import LibraryService
from streamarr.modules.media.schemas.media_edit import (
    ImageFormat,
    ImageType,
    MediaImagesResponse,
    MediaImagesUpdate,
    MediaImageTransformResponse,
    MediaImageUpdate,
    MediaImageUpload,
    MediaImageUploadResponse,
    RemoteImageResult,
    RemoteImageSearchResponse,
    RemoteImageSelect,
)
from streamarr.modules.media.services.media_access import (
    require_media_read_access,
)
from streamarr.modules.media.services.normalizers import (
    _find_remote_image,
    _image_language_matches,
    _normalize_remote_image,
    _provider_id_for_media_item,
    _provider_media_type,
    _remote_image_candidates,
)
from streamarr.modules.metadata.services.metadata import MetadataService

logger = logging.getLogger(__name__)

router = APIRouter()


_IMAGE_UPLOAD_TYPES = {
    "image/jpeg": ("jpg", lambda data: data.startswith(b"\xff\xd8\xff")),
    "image/png": ("png", lambda data: data.startswith(b"\x89PNG\r\n\x1a\n")),
    "image/webp": (
        "webp",
        lambda data: data.startswith(b"RIFF") and data[8:12] == b"WEBP",
    ),
    "image/avif": ("avif", lambda data: data[4:8] == b"ftyp" and b"avif" in data[8:32]),
}
_MAX_UPLOADED_IMAGE_BYTES = 10 * 1024 * 1024
# The artwork proxy stays public because browsers load it via <img> tags that
# cannot send the bearer token. Guard it instead with a per-client request rate
# limit and an output-resolution cap so anonymous callers cannot use it for
# CPU/bandwidth amplification.
_ARTWORK_PROXY_RATE_LIMIT = 600  # upstream fetches per minute per client
_ARTWORK_PROXY_RATE_PERIOD_MINUTES = 1
_MAX_PROXY_OUTPUT_PIXELS = 4096 * 4096


def _decode_image_upload(payload: MediaImageUpload) -> tuple[bytes, str, str]:
    content_type = payload.content_type.split(";", 1)[0].strip().lower()
    type_config = _IMAGE_UPLOAD_TYPES.get(content_type)
    if type_config is None:
        raise HTTPException(status_code=400, detail="Unsupported image content type")

    try:
        image_bytes = base64.b64decode(payload.content_base64, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(status_code=400, detail="Invalid base64 image content")

    if not image_bytes:
        raise HTTPException(status_code=400, detail="Image content is empty")
    if len(image_bytes) > _MAX_UPLOADED_IMAGE_BYTES:
        raise HTTPException(status_code=413, detail="Image content is too large")

    extension, validator = type_config
    if not validator(image_bytes):
        raise HTTPException(
            status_code=400, detail="Image bytes do not match content type"
        )
    return image_bytes, content_type, extension


def _stored_image_path(asset_name: str) -> Path:
    if "/" in asset_name or "\\" in asset_name:
        raise HTTPException(status_code=404, detail="Image not found")
    path = (_artwork_storage_root() / asset_name).resolve()
    if not path.is_relative_to(_artwork_storage_root()):
        raise HTTPException(status_code=404, detail="Image not found")
    return path


def _stored_image_media_type(storage_path: Path) -> str:
    extension = storage_path.suffix.lower().lstrip(".")
    return {
        "jpg": "image/jpeg",
        "jpeg": "image/jpeg",
        "png": "image/png",
        "webp": "image/webp",
        "avif": "image/avif",
        "gif": "image/gif",
    }.get(extension, "application/octet-stream")


def _transformed_image_bytes_response(
    image_bytes: bytes,
    *,
    content_type: str,
    width: int | None,
    height: int | None,
    max_width: int | None,
    max_height: int | None,
    quality: int | None,
    image_format: ImageFormat | None,
    fill_width: int | None,
    fill_height: int | None,
) -> Response:
    content, media_type = _transform_image_bytes(
        image_bytes,
        content_type=content_type,
        width=width,
        height=height,
        max_width=max_width,
        max_height=max_height,
        quality=quality,
        image_format=image_format,
        fill_width=fill_width,
        fill_height=fill_height,
    )
    return Response(
        content=content,
        media_type=media_type,
    )


def _transformed_image_response(
    storage_path: Path,
    *,
    width: int | None,
    height: int | None,
    max_width: int | None,
    max_height: int | None,
    quality: int | None,
    image_format: ImageFormat | None,
    fill_width: int | None,
    fill_height: int | None,
) -> Response:
    try:
        from PIL import Image, UnidentifiedImageError
    except ImportError:
        raise HTTPException(
            status_code=501,
            detail="Image transform backend is not installed",
        )

    try:
        with Image.open(storage_path) as source_image:
            image = source_image.convert("RGBA")
    except UnidentifiedImageError:
        raise HTTPException(status_code=415, detail="Stored image is not transformable")

    image = _apply_image_transform(
        image,
        width=width,
        height=height,
        max_width=max_width,
        max_height=max_height,
        fill_width=fill_width,
        fill_height=fill_height,
    )

    output_format = _pil_format_for_image_format(image_format, storage_path)
    return Response(
        content=_serialize_transformed_image(image, output_format, quality),
        media_type=_image_media_type_for_pil_format(output_format),
    )


def _enforce_proxy_output_limit(
    *,
    width: int | None,
    height: int | None,
    max_width: int | None,
    max_height: int | None,
    fill_width: int | None,
    fill_height: int | None,
) -> None:
    """Reject transforms whose output resolution exceeds the public-proxy cap."""
    for target_width, target_height in (
        (fill_width, fill_height),
        (width, height),
        (max_width, max_height),
    ):
        if (
            target_width
            and target_height
            and target_width * target_height > _MAX_PROXY_OUTPUT_PIXELS
        ):
            raise HTTPException(
                status_code=422,
                detail="Requested artwork dimensions exceed the allowed size",
            )


@router.get("/images/proxy")
async def proxy_artwork_image(
    request: Request,
    url: str = Query(..., min_length=1, max_length=4096),
    width: int | None = Query(None, ge=1, le=8192),
    height: int | None = Query(None, ge=1, le=8192),
    max_width: int | None = Query(None, ge=1, le=8192),
    max_height: int | None = Query(None, ge=1, le=8192),
    quality: int | None = Query(None, ge=1, le=100),
    format: ImageFormat | None = Query(None),
    fill_width: int | None = Query(None, ge=1, le=8192),
    fill_height: int | None = Query(None, ge=1, le=8192),
):
    """Proxy and optionally cache remote artwork from known metadata providers.

    Public by necessity (served into ``<img>`` tags), so it is guarded by an
    output-resolution cap plus a rate limit that only covers the *upstream*
    fetch path: a library page legitimately pulls hundreds of posters, and
    throttling those would just break images that are already on disk.
    """
    return await _artwork_response(
        request,
        url=url,
        width=width,
        height=height,
        max_width=max_width,
        max_height=max_height,
        quality=quality,
        format=format,
        fill_width=fill_width,
        fill_height=fill_height,
    )


async def _artwork_response(
    request: Request,
    *,
    url: str,
    width: int | None,
    height: int | None,
    max_width: int | None,
    max_height: int | None,
    quality: int | None,
    format: ImageFormat | None,
    fill_width: int | None,
    fill_height: int | None,
):
    _validate_artwork_proxy_url(url)
    _enforce_proxy_output_limit(
        width=width,
        height=height,
        max_width=max_width,
        max_height=max_height,
        fill_width=fill_width,
        fill_height=fill_height,
    )

    artwork_host = urlsplit(url).hostname or "unknown"

    transform_params = {
        key: value
        for key, value in {
            "width": width,
            "height": height,
            "max_width": max_width,
            "max_height": max_height,
            "quality": quality,
            "format": format,
            "fill_width": fill_width,
            "fill_height": fill_height,
        }.items()
        if value is not None
    }
    cache_key = _artwork_cache_key(url, transform_params)
    cache_enabled = _artwork_cache_enabled()
    if_none_match = request.headers.get("if-none-match")

    async with _artwork_lock(cache_key) if cache_enabled else nullcontext():
        if cache_enabled and (cached_path := _cached_artwork(cache_key)):
            media_type = _stored_image_media_type(cached_path)
            headers = _artwork_headers(cache_key, "hit")
            record_artwork_cache_event("hit", artwork_host)
            if if_none_match == headers["ETag"]:
                record_artwork_cache_event("not_modified", artwork_host)
                return Response(status_code=304, headers=headers)
            return FileResponse(cached_path, media_type=media_type, headers=headers)

        # Cache miss: this request is about to hit the upstream CDN, so it is the
        # one worth budgeting. ``real_client_ip`` walks the trusted-proxy chain —
        # using ``request.client.host`` here made every user share the *nginx*
        # container's single bucket.
        client_host = real_client_ip(request) or "anonymous"
        rate_key = uuid.uuid5(uuid.NAMESPACE_URL, f"artwork-proxy:{client_host}")
        try:
            within_limit = await check_and_record(
                rate_key,
                "artwork_proxy",
                _ARTWORK_PROXY_RATE_LIMIT,
                _ARTWORK_PROXY_RATE_PERIOD_MINUTES,
            )
        except (
            Exception
        ) as exc:  # best-effort: never break <img> rendering on Redis hiccups
            logger.debug("Artwork proxy rate-limit check failed open: %s", exc)
            within_limit = True
        if not within_limit:
            raise HTTPException(
                status_code=429,
                detail="Artwork proxy rate limit reached. Please wait.",
            )

        content, media_type = await image_cache.fetch_remote_image(url)
        if transform_params:
            content, media_type = await asyncio.to_thread(
                _transform_image_bytes,
                content,
                content_type=media_type,
                width=width,
                height=height,
                max_width=max_width,
                max_height=max_height,
                quality=quality,
                image_format=format,
                fill_width=fill_width,
                fill_height=fill_height,
            )

        cache_status = "disabled"
        if cache_enabled:
            cache_path = _artwork_cache_path(cache_key, media_type)
            await asyncio.to_thread(_write_artwork_cache_file, cache_path, content)
            cache_status = "miss"

        record_artwork_cache_event(cache_status, artwork_host)
        headers = _artwork_headers(cache_key, cache_status)
        if if_none_match == headers["ETag"] and cache_enabled:
            return Response(status_code=304, headers=headers)
        return Response(content=content, media_type=media_type, headers=headers)


@router.get("/{item_guid}/images", response_model=MediaImagesResponse)
async def get_media_images(
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
    item_guid: uuid.UUID,
):
    """Return poster/backdrop image paths for a media item."""
    service = LibraryService(db)
    media_item = await service.get_media_item(item_guid)
    if not media_item:
        raise HTTPException(status_code=404, detail="Media item not found")

    require_media_read_access(
        current_user,
        permissions,
        media_item,
        hide_age_denials=True,
    )

    return MediaImagesResponse(
        poster_path=media_item.poster_path,
        backdrop_path=media_item.backdrop_path,
    )


@router.get("/{item_guid}/images/remote", response_model=RemoteImageSearchResponse)
async def search_media_remote_images(
    db: DatabaseSession,
    current_user: CurrentUser,  # noqa: ARG001
    item_guid: uuid.UUID,
    image_type: ImageType | None = Query(None),
    provider: str | None = Query(None),
    language: str | None = Query(None, max_length=16),
    include_language_neutral: bool = Query(True),
):
    """Return remote image candidates stored for a media item."""
    service = LibraryService(db)
    media_item = await service.get_media_item(item_guid)
    if not media_item:
        raise HTTPException(status_code=404, detail="Media item not found")

    provider_filter = provider.strip().lower() if provider else None
    candidates = []
    for candidate in _remote_image_candidates(media_item):
        if image_type and candidate["image_type"] != image_type:
            continue
        if provider_filter and candidate["provider"].lower() != provider_filter:
            continue
        if not _image_language_matches(
            candidate,
            language=language,
            include_language_neutral=include_language_neutral,
        ):
            continue
        candidates.append(candidate)

    candidates.sort(
        key=lambda item: item.get("score") if item.get("score") is not None else 0,
        reverse=True,
    )
    items = [RemoteImageResult(**candidate) for candidate in candidates]
    return RemoteImageSearchResponse(items=items, total=len(items))


@router.get("/{item_guid}/images/remote/live", response_model=RemoteImageSearchResponse)
async def search_live_media_remote_images(
    db: DatabaseSession,
    current_user: CurrentSuperuser,  # noqa: ARG001
    item_guid: uuid.UUID,
    provider: str,
    provider_id: str | None = Query(None),
    image_type: ImageType | None = Query(None),
    language: str | None = Query(None, max_length=16),
    include_language_neutral: bool = Query(True),
):
    """Fetch remote image candidates from a configured metadata provider."""
    service = LibraryService(db)
    media_item = await service.get_media_item(item_guid)
    if not media_item:
        raise HTTPException(status_code=404, detail="Media item not found")

    provider_key = provider.strip().lower()
    resolved_provider_id = provider_id or _provider_id_for_media_item(
        media_item,
        provider_key,
    )
    if not resolved_provider_id:
        raise HTTPException(status_code=422, detail="Provider id is required")

    try:
        raw_candidates = await MetadataService(db).search_remote_images(
            domain=provider_key,
            provider_id=resolved_provider_id,
            media_type=_provider_media_type(media_item),
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    candidates = []
    for raw_candidate in raw_candidates:
        candidate = _normalize_remote_image(raw_candidate)
        if candidate is None:
            continue
        if image_type and candidate["image_type"] != image_type:
            continue
        if not _image_language_matches(
            candidate,
            language=language,
            include_language_neutral=include_language_neutral,
        ):
            continue
        candidates.append(candidate)
    candidates.sort(
        key=lambda item: item.get("score") if item.get("score") is not None else 0,
        reverse=True,
    )
    items = [RemoteImageResult(**candidate) for candidate in candidates]
    return RemoteImageSearchResponse(items=items, total=len(items))


@router.get(
    "/{item_guid}/images/{image_type}/transform",
    response_model=MediaImageTransformResponse,
)
async def get_media_image_transform(
    db: DatabaseSession,
    current_user: CurrentUser,  # noqa: ARG001
    item_guid: uuid.UUID,
    image_type: ImageType,
    width: int | None = Query(None, ge=1, le=8192),
    height: int | None = Query(None, ge=1, le=8192),
    max_width: int | None = Query(None, ge=1, le=8192),
    max_height: int | None = Query(None, ge=1, le=8192),
    quality: int | None = Query(None, ge=1, le=100),
    format: ImageFormat | None = Query(None),
    fill_width: int | None = Query(None, ge=1, le=8192),
    fill_height: int | None = Query(None, ge=1, le=8192),
):
    """Return a normalized image transform descriptor for clients/proxies."""
    service = LibraryService(db)
    media_item = await service.get_media_item(item_guid)
    if not media_item:
        raise HTTPException(status_code=404, detail="Media item not found")

    source_url = (
        media_item.poster_path if image_type == "poster" else media_item.backdrop_path
    )
    if not source_url:
        raise HTTPException(
            status_code=404, detail=f"{image_type.title()} image not found"
        )

    transform_params = {
        key: value
        for key, value in {
            "width": width,
            "height": height,
            "max_width": max_width,
            "max_height": max_height,
            "quality": quality,
            "format": format,
            "fill_width": fill_width,
            "fill_height": fill_height,
        }.items()
        if value is not None
    }
    return MediaImageTransformResponse(
        image_type=image_type,
        source_url=source_url,
        transformed_url=_append_image_transform_query(source_url, transform_params),
        width=width,
        height=height,
        max_width=max_width,
        max_height=max_height,
        quality=quality,
        format=format,
        fill_width=fill_width,
        fill_height=fill_height,
    )


@router.get("/{item_guid}/images/{image_type}/proxy")
async def proxy_media_image(
    request: Request,
    db: DatabaseSession,
    current_user: CurrentUser,  # noqa: ARG001
    item_guid: uuid.UUID,
    image_type: ImageType,
    width: int | None = Query(None, ge=1, le=8192),
    height: int | None = Query(None, ge=1, le=8192),
    max_width: int | None = Query(None, ge=1, le=8192),
    max_height: int | None = Query(None, ge=1, le=8192),
    quality: int | None = Query(None, ge=1, le=100),
    format: ImageFormat | None = Query(None),
    fill_width: int | None = Query(None, ge=1, le=8192),
    fill_height: int | None = Query(None, ge=1, le=8192),
):
    """Fetch and return the selected remote poster/backdrop through streamarr."""
    service = LibraryService(db)
    media_item = await service.get_media_item(item_guid)
    if not media_item:
        raise HTTPException(status_code=404, detail="Media item not found")

    source_url = (
        media_item.poster_path if image_type == "poster" else media_item.backdrop_path
    )
    if not source_url:
        raise HTTPException(
            status_code=404, detail=f"{image_type.title()} image not found"
        )

    if is_provider_artwork(source_url):
        response = await _artwork_response(
            request,
            url=source_url,
            width=width,
            height=height,
            max_width=max_width,
            max_height=max_height,
            quality=quality,
            format=format,
            fill_width=fill_width,
            fill_height=fill_height,
        )
        # The selected artwork can change while the item's endpoint stays stable.
        response.headers["Cache-Control"] = "private, max-age=600"
        response.headers["Vary"] = "Authorization"
        return response

    content, media_type = await image_cache.fetch_remote_image(source_url)
    should_transform = any(
        value is not None
        for value in (
            width,
            height,
            max_width,
            max_height,
            quality,
            format,
            fill_width,
            fill_height,
        )
    )
    if should_transform:
        return await asyncio.to_thread(
            _transformed_image_bytes_response,
            content,
            content_type=media_type,
            width=width,
            height=height,
            max_width=max_width,
            max_height=max_height,
            quality=quality,
            image_format=format,
            fill_width=fill_width,
            fill_height=fill_height,
        )
    return Response(content=content, media_type=media_type)


@router.put("/{item_guid}/images/{image_type}", response_model=MediaImagesResponse)
async def set_media_image(
    db: DatabaseSession,
    current_user: CurrentSuperuser,  # noqa: ARG001
    item_guid: uuid.UUID,
    image_type: ImageType,
    payload: MediaImageUpdate,
):
    """Set or replace a poster/backdrop path for a media item."""
    service = LibraryService(db)
    field_name = "poster_path" if image_type == "poster" else "backdrop_path"
    media_item = await service.update_media_item(
        item_guid, **{field_name: payload.path}
    )
    if not media_item:
        raise HTTPException(status_code=404, detail="Media item not found")
    await clear_rendered_layout_cache("media_artwork_changed")
    return MediaImagesResponse(
        poster_path=media_item.poster_path,
        backdrop_path=media_item.backdrop_path,
    )


@router.post(
    "/{item_guid}/images/{image_type}/upload",
    response_model=MediaImageUploadResponse,
)
async def upload_media_image(
    db: DatabaseSession,
    current_user: CurrentSuperuser,
    item_guid: uuid.UUID,
    image_type: ImageType,
    payload: MediaImageUpload,
):
    """Persist uploaded poster/backdrop image content and select it for the item."""
    service = LibraryService(db)
    media_item = await service.get_media_item(item_guid)
    if not media_item:
        raise HTTPException(status_code=404, detail="Media item not found")

    image_bytes, content_type, extension = _decode_image_upload(payload)
    asset_name = f"{item_guid}-{image_type}-{uuid.uuid4().hex}.{extension}"
    storage_path = _stored_image_path(asset_name)
    storage_path.write_bytes(image_bytes)

    stored_path = f"/api/media/{item_guid}/images/{image_type}/content/{asset_name}"
    field_name = "poster_path" if image_type == "poster" else "backdrop_path"
    updated = await service.update_media_item(
        item_guid,
        commit=False,
        **{field_name: stored_path},
    )
    if not updated:
        storage_path.unlink(missing_ok=True)
        raise HTTPException(status_code=404, detail="Media item not found")

    await ActivityLogService(db).create(
        ActivityLogCreate(
            event_type="metadata.image_upload",
            message=f"Uploaded {image_type} image for {updated.title}",
            entity_type="media_item",
            entity_guid=updated.guid,
            extra_data=json.dumps(
                {
                    "image_type": image_type,
                    "content_type": content_type,
                    "file_name": payload.file_name,
                    "path": stored_path,
                    "size_bytes": len(image_bytes),
                },
                sort_keys=True,
            ),
        ),
        actor_guid=current_user.guid,
        commit=False,
    )
    await service.media.commit_metadata(updated)

    await clear_rendered_layout_cache("media_artwork_changed")
    return MediaImageUploadResponse(
        poster_path=updated.poster_path,
        backdrop_path=updated.backdrop_path,
        stored_path=stored_path,
        content_type=content_type,
        size_bytes=len(image_bytes),
    )


@router.get("/{item_guid}/images/{image_type}/content/{asset_name}")
async def get_uploaded_media_image_content(
    db: DatabaseSession,
    current_user: CurrentUser,  # noqa: ARG001
    item_guid: uuid.UUID,
    image_type: ImageType,
    asset_name: str,
):
    """Serve locally uploaded poster/backdrop content selected for a media item."""
    service = LibraryService(db)
    media_item = await service.get_media_item(item_guid)
    if not media_item:
        raise HTTPException(status_code=404, detail="Media item not found")

    selected_path = (
        media_item.poster_path if image_type == "poster" else media_item.backdrop_path
    )
    expected_path = f"/api/media/{item_guid}/images/{image_type}/content/{asset_name}"
    if selected_path != expected_path:
        raise HTTPException(status_code=404, detail="Image not found")

    storage_path = _stored_image_path(asset_name)
    if not storage_path.is_file():
        raise HTTPException(status_code=404, detail="Image not found")

    return FileResponse(
        storage_path,
        media_type=_stored_image_media_type(storage_path),
        headers={"Cache-Control": "private, max-age=600", "Vary": "Authorization"},
    )


@router.get("/{item_guid}/images/{image_type}/content/{asset_name}/transform")
async def transform_uploaded_media_image_content(
    db: DatabaseSession,
    current_user: CurrentUser,  # noqa: ARG001
    item_guid: uuid.UUID,
    image_type: ImageType,
    asset_name: str,
    width: int | None = Query(None, ge=1, le=8192),
    height: int | None = Query(None, ge=1, le=8192),
    max_width: int | None = Query(None, ge=1, le=8192),
    max_height: int | None = Query(None, ge=1, le=8192),
    quality: int | None = Query(None, ge=1, le=100),
    format: ImageFormat | None = Query(None),
    fill_width: int | None = Query(None, ge=1, le=8192),
    fill_height: int | None = Query(None, ge=1, le=8192),
):
    """Serve resized/transcoded content for a locally uploaded poster/backdrop."""
    service = LibraryService(db)
    media_item = await service.get_media_item(item_guid)
    if not media_item:
        raise HTTPException(status_code=404, detail="Media item not found")

    selected_path = (
        media_item.poster_path if image_type == "poster" else media_item.backdrop_path
    )
    expected_path = f"/api/media/{item_guid}/images/{image_type}/content/{asset_name}"
    if selected_path != expected_path:
        raise HTTPException(status_code=404, detail="Image not found")

    storage_path = _stored_image_path(asset_name)
    if not storage_path.is_file():
        raise HTTPException(status_code=404, detail="Image not found")

    return await asyncio.to_thread(
        _transformed_image_response,
        storage_path,
        width=width,
        height=height,
        max_width=max_width,
        max_height=max_height,
        quality=quality,
        image_format=format,
        fill_width=fill_width,
        fill_height=fill_height,
    )


@router.put("/{item_guid}/images", response_model=MediaImagesResponse)
async def set_media_images(
    db: DatabaseSession,
    current_user: CurrentSuperuser,
    item_guid: uuid.UUID,
    payload: MediaImagesUpdate,
):
    """Set poster/backdrop paths in one request."""
    service = LibraryService(db)
    update_data = payload.model_dump(exclude_unset=True)
    if not update_data:
        media_item = await service.get_media_item(item_guid)
    else:
        media_item = await service.update_media_item(
            item_guid,
            commit=False,
            **update_data,
        )
    if not media_item:
        raise HTTPException(status_code=404, detail="Media item not found")

    await ActivityLogService(db).create(
        ActivityLogCreate(
            event_type="metadata.images_update",
            message=f"Updated images for {media_item.title}",
            entity_type="media_item",
            entity_guid=media_item.guid,
            extra_data=json.dumps(
                {"updated_fields": sorted(update_data.keys())},
                sort_keys=True,
            ),
        ),
        actor_guid=current_user.guid,
        commit=False,
    )
    await service.media.commit_metadata(media_item)
    await clear_rendered_layout_cache("media_artwork_changed")
    return MediaImagesResponse(
        poster_path=media_item.poster_path,
        backdrop_path=media_item.backdrop_path,
    )


@router.put(
    "/{item_guid}/images/{image_type}/remote", response_model=MediaImagesResponse
)
async def select_media_remote_image(
    db: DatabaseSession,
    current_user: CurrentSuperuser,
    item_guid: uuid.UUID,
    image_type: ImageType,
    payload: RemoteImageSelect,
):
    """Select a remote image candidate as the poster/backdrop path."""
    service = LibraryService(db)
    media_item = await service.get_media_item(item_guid)
    if not media_item:
        raise HTTPException(status_code=404, detail="Media item not found")

    candidate = _find_remote_image(
        media_item,
        image_type=image_type,
        provider=payload.provider,
        provider_id=payload.provider_id,
    )
    if not candidate:
        raise HTTPException(status_code=404, detail="Remote image not found")

    field_name = "poster_path" if image_type == "poster" else "backdrop_path"
    updated = await service.update_media_item(
        item_guid,
        commit=False,
        **{field_name: candidate["url"]},
    )
    if not updated:
        raise HTTPException(status_code=404, detail="Media item not found")

    await ActivityLogService(db).create(
        ActivityLogCreate(
            event_type="metadata.remote_image_select",
            message=f"Selected {image_type} image for {updated.title}",
            entity_type="media_item",
            entity_guid=updated.guid,
            extra_data=json.dumps(
                {
                    "image_type": image_type,
                    "provider": candidate["provider"],
                    "provider_id": candidate["provider_id"],
                    "url": candidate["url"],
                },
                sort_keys=True,
            ),
        ),
        actor_guid=current_user.guid,
        commit=False,
    )
    await service.media.commit_metadata(updated)

    await clear_rendered_layout_cache("media_artwork_changed")
    return MediaImagesResponse(
        poster_path=updated.poster_path,
        backdrop_path=updated.backdrop_path,
    )


@router.delete("/{item_guid}/images/{image_type}", response_model=MediaImagesResponse)
async def delete_media_image(
    db: DatabaseSession,
    current_user: CurrentSuperuser,  # noqa: ARG001
    item_guid: uuid.UUID,
    image_type: ImageType,
):
    """Clear a poster/backdrop path for a media item."""
    service = LibraryService(db)
    field_name = "poster_path" if image_type == "poster" else "backdrop_path"
    media_item = await service.update_media_item(item_guid, **{field_name: None})
    if not media_item:
        raise HTTPException(status_code=404, detail="Media item not found")
    await clear_rendered_layout_cache("media_artwork_changed")
    return MediaImagesResponse(
        poster_path=media_item.poster_path,
        backdrop_path=media_item.backdrop_path,
    )


@router.delete("/{item_guid}/images", response_model=MediaImagesResponse)
async def delete_media_images(
    db: DatabaseSession,
    current_user: CurrentSuperuser,
    item_guid: uuid.UUID,
):
    """Clear all stored artwork paths for a media item."""
    service = LibraryService(db)
    media_item = await service.update_media_item(
        item_guid,
        commit=False,
        poster_path=None,
        backdrop_path=None,
    )
    if not media_item:
        raise HTTPException(status_code=404, detail="Media item not found")

    await ActivityLogService(db).create(
        ActivityLogCreate(
            event_type="metadata.images_delete",
            message=f"Cleared images for {media_item.title}",
            entity_type="media_item",
            entity_guid=media_item.guid,
            extra_data=json.dumps(
                {"cleared_fields": ["poster_path", "backdrop_path"]},
                sort_keys=True,
            ),
        ),
        actor_guid=current_user.guid,
        commit=False,
    )
    await service.media.commit_metadata(media_item)
    await clear_rendered_layout_cache("media_artwork_changed")
    return MediaImagesResponse(
        poster_path=media_item.poster_path,
        backdrop_path=media_item.backdrop_path,
    )
