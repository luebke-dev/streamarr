"""Small, self-contained pictures for existing account and social responses."""

import base64
import binascii
from io import BytesIO

from fastapi import HTTPException
from PIL import Image

from streamarr.modules.artwork.services.artwork import (
    apply_image_transform,
    serialize_transformed_image,
)

PICTURE_PREFIX = "data:image/webp;base64,"
_THUMB_SIZE = 128
_MAX_EDGE = 512


def encode_avatar(encoded: str) -> str:
    """Decode a local thumbnail, drop original metadata and bound list payloads."""
    try:
        raw = base64.b64decode(encoded, validate=True)
        with Image.open(BytesIO(raw), formats=("JPEG", "PNG", "WEBP")) as source:
            if max(source.size) > _MAX_EDGE or getattr(source, "is_animated", False):
                raise ValueError("Invalid thumbnail dimensions or animation")
            image = source.convert("RGBA")
            image.info.clear()
        square = apply_image_transform(
            image,
            width=None,
            height=None,
            max_width=None,
            max_height=None,
            fill_width=_THUMB_SIZE,
            fill_height=_THUMB_SIZE,
        )
        for quality in (82, 60, 38):
            content = serialize_transformed_image(square, "WEBP", quality)
            if len(content) <= 16 * 1024:
                return PICTURE_PREFIX + base64.b64encode(content).decode("ascii")
    except (
        binascii.Error,
        ValueError,
        OSError,
        SyntaxError,
        Image.DecompressionBombError,
    ):
        pass
    raise HTTPException(422, "Invalid profile picture")
