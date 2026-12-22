"""Canonical storage for uploaded and library-local artwork assets."""

from __future__ import annotations

import hashlib
import os
import tempfile
import uuid
from io import BytesIO
from pathlib import Path

from streamarr.modules.computing.services.media_probe import open_regular_file

_MAX_IMAGE_BYTES = 15 * 1024 * 1024
_FORMATS = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp", "AVIF": "avif"}
_ALLOWED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".avif"}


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


def store_local_artwork(
    media_guid: uuid.UUID,
    image_type: str,
    source_path: Path,
) -> str | None:
    """Read the exact regular file we validated. Never resolve a local sidecar."""
    if source_path.suffix.casefold() not in _ALLOWED_EXTENSIONS:
        return None
    try:
        with open_regular_file(source_path, follow_symlinks=False) as source:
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
    target = artwork_storage_root() / asset_name
    if not target.is_file():
        staging = target.with_name(f".{uuid.uuid4().hex}.part")
        try:
            staging.write_bytes(content)
            staging.replace(target)
        finally:
            staging.unlink(missing_ok=True)
    return f"/api/media/{media_guid}/images/{image_type}/content/{asset_name}"
