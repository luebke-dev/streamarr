"""Canonical storage for uploaded and library-local artwork assets."""

from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
import uuid
from io import BytesIO
from pathlib import Path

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
    """Copy trusted library-local artwork into Streamarr-managed storage."""
    extension = source_path.suffix.casefold()
    if extension not in _ALLOWED_EXTENSIONS or not source_path.is_file():
        return None
    stat = source_path.stat()
    asset_name = f"{media_guid}-{image_type}-local-{stat.st_mtime_ns}{extension}"
    return _store_artwork(media_guid, image_type, asset_name, source_path)


def store_embedded_cover(media_guid: uuid.UUID, content: bytes) -> str | None:
    """Verify a supported cover without letting file tags choose the asset name."""
    from PIL import Image

    try:
        with Image.open(BytesIO(content), formats=["JPEG", "PNG", "WEBP"]) as image:
            if image.width * image.height > 32_000_000 or getattr(
                image, "is_animated", False
            ):
                return None
            extension = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp"}[image.format]
            image.verify()
    except (ValueError, SyntaxError, OSError, Image.DecompressionBombError):
        return None
    version = hashlib.sha256(content).hexdigest()[:20]
    name = f"{media_guid}-poster-embedded-{version}.{extension}"
    return _store_artwork(media_guid, "poster", name, content)


def _store_artwork(media_guid, image_type, asset_name, source: Path | bytes) -> str:
    target = artwork_storage_root() / asset_name
    if not target.is_file():
        staging = target.with_name(f".{uuid.uuid4().hex}.part")
        try:
            if isinstance(source, bytes):
                staging.write_bytes(source)
            else:
                shutil.copyfile(source, staging)
            staging.replace(target)
        finally:
            staging.unlink(missing_ok=True)
    return f"/api/media/{media_guid}/images/{image_type}/content/{asset_name}"
