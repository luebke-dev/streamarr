"""Canonical storage for uploaded and library-local artwork assets."""

from __future__ import annotations

import hashlib
import os
import re
import stat
import tempfile
import uuid
from io import BytesIO
from pathlib import Path

from streamarr.infrastructure.storage.files import open_regular_file, pinned_directory

_MAX_IMAGE_BYTES = 15 * 1024 * 1024
_FORMATS = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp", "AVIF": "avif"}
_ALLOWED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".avif"}
_ASSET = re.compile(
    r"(?P<item>[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12})-"
    r"(?P<kind>poster|backdrop)-"
    r"(?:[0-9a-f]{32}|(?:local|embedded)-[0-9a-f]{20})\.(?:jpg|jpeg|png|webp|avif)"
)


def artwork_storage_root() -> Path:
    configured = os.getenv("STREAMARR_ARTWORK_DIR") or os.getenv(
        "STREAMARR_ARTWORK_CACHE_DIR"
    )
    if configured:
        root = Path(configured)
    elif Path("/cache").is_dir():
        root = Path("/cache/artwork")
    else:
        root = Path(tempfile.gettempdir()) / "streamarr-artwork"
    root.mkdir(parents=True, exist_ok=True)
    return root.resolve()


def _validate_asset(asset_name: str, media_guid: uuid.UUID, image_type: str) -> None:
    match = _ASSET.fullmatch(asset_name)
    if not match or match["item"] != str(media_guid) or match["kind"] != image_type:
        raise ValueError("Invalid artwork name")


def asset_url(media_guid: uuid.UUID, image_type: str, asset_name: str) -> str:
    _validate_asset(asset_name, media_guid, image_type)
    return f"/api/media/{media_guid}/images/{image_type}/content/{asset_name}"


def owns_artwork(media_guid: uuid.UUID, image_type: str, path: str | None) -> bool:
    """Local assets must belong to this item. Songs may inherit an album URL."""
    if not path:
        return False
    if not path.startswith("/api/media/"):
        return True
    try:
        return path == asset_url(media_guid, image_type, path.rsplit("/", 1)[-1])
    except ValueError:
        return False


def read_asset(media_guid: uuid.UUID, image_type: str, asset_name: str) -> bytes:
    _validate_asset(asset_name, media_guid, image_type)
    with open_regular_file(artwork_storage_root() / asset_name) as stream:
        if os.fstat(stream.fileno()).st_size > _MAX_IMAGE_BYTES:
            raise ValueError("Oversized artwork")
        data = stream.read(_MAX_IMAGE_BYTES + 1)
    if not 0 < len(data) <= _MAX_IMAGE_BYTES:
        raise ValueError("Invalid artwork size")
    return data


def _cached_asset(directory: int, name: str, size: int) -> bool:
    try:
        info = os.stat(name, dir_fd=directory, follow_symlinks=False)
    except FileNotFoundError:
        return False
    if not stat.S_ISREG(info.st_mode) or info.st_size != size:
        raise FileExistsError("Artwork cache entry is invalid")
    return True


def _publish_asset(
    media_guid: uuid.UUID, image_type: str, asset_name: str, data: bytes, *, reuse: bool
) -> str:
    """Publish a complete file exclusively, never replacing an existing entry."""
    url = asset_url(media_guid, image_type, asset_name)
    with pinned_directory(artwork_storage_root()) as directory:
        if reuse and _cached_asset(directory, asset_name, len(data)):
            return url
        staging = f".{uuid.uuid4().hex}.part"
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        fd = os.open(staging, flags, 0o600, dir_fd=directory)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
            try:
                os.link(
                    staging,
                    asset_name,
                    src_dir_fd=directory,
                    dst_dir_fd=directory,
                    follow_symlinks=False,
                )
            except FileExistsError:
                if not reuse or not _cached_asset(directory, asset_name, len(data)):
                    raise
        finally:
            os.unlink(staging, dir_fd=directory)
    return url


def store_upload(
    media_guid: uuid.UUID, image_type: str, extension: str, content: bytes
) -> str:
    asset = f"{media_guid}-{image_type}-{uuid.uuid4().hex}.{extension}"
    return _publish_asset(media_guid, image_type, asset, content, reuse=False)


def discard_upload(media_guid: uuid.UUID, image_type: str, url: str) -> None:
    name = url.rsplit("/", 1)[-1]
    if (
        asset_url(media_guid, image_type, name) != url
        or "-local-" in name
        or "-embedded-" in name
    ):
        raise ValueError("Expected an uploaded asset")
    with pinned_directory(artwork_storage_root()) as directory:
        try:
            os.unlink(name, dir_fd=directory)
        except FileNotFoundError:
            pass


def store_local_artwork(
    media_guid: uuid.UUID,
    image_type: str,
    source_path: Path,
) -> str | None:
    """Read the exact regular file we validated. Never resolve a local sidecar."""
    if source_path.suffix.casefold() not in _ALLOWED_EXTENSIONS:
        return None
    try:
        with open_regular_file(source_path) as source:
            if os.fstat(source.fileno()).st_size > _MAX_IMAGE_BYTES:
                return None
            content = source.read(_MAX_IMAGE_BYTES + 1)
    except (OSError, ValueError):
        return None
    return _store_artwork(media_guid, image_type, "local", content)


def store_embedded_cover(media_guid: uuid.UUID, content: bytes) -> str | None:
    return _store_artwork(media_guid, "poster", "embedded", content)


def _store_artwork(media_guid, image_type, origin: str, content: bytes) -> str | None:
    """Use the verified format and content hash for both sidecars and embedded artwork."""
    from PIL import Image

    if not content or len(content) > _MAX_IMAGE_BYTES:
        return None
    try:
        with Image.open(BytesIO(content), formats=list(_FORMATS)) as image:
            if image.width * image.height > 32_000_000 or getattr(
                image, "is_animated", False
            ):
                return None
            extension = _FORMATS[image.format]
            image.verify()
    except (ValueError, KeyError, SyntaxError, OSError, Image.DecompressionBombError):
        return None
    version = hashlib.sha256(content).hexdigest()[:20]
    asset_name = f"{media_guid}-{image_type}-{origin}-{version}.{extension}"
    try:
        return _publish_asset(media_guid, image_type, asset_name, content, reuse=True)
    except (OSError, ValueError):
        return None
