"""Scene previews for authenticated device and admin playback sessions."""

import asyncio
from io import BytesIO
from uuid import UUID

from fastapi import Response
from PIL import Image
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.media.models.media import MediaFile
from streamarr.modules.playback.services import trickplay


def _video_scene(path: str, position: int) -> bytes | None:
    """Read one cell from the existing 10x10 seek preview, never launch an encoder."""
    sheet, cell = divmod(max(position, 0) // 10, 100)
    try:
        # ffmpeg's image2 sequence starts at one. Use the actual tile size
        # since the generator preserves the aspect ratio of each video.
        sprite = trickplay.cache_dir(path) / f"sprite_{sheet + 1:03d}.webp"
        with Image.open(sprite, formats=["WEBP"]) as image:
            if image.width > 6400 or image.height > 6400:
                return None
            w, h = image.width // 10, image.height // 10
            if not w or not h or image.width % 10 or image.height % 10:
                return None
            y, x = divmod(cell, 10)
            frame = image.crop((x * w, y * h, (x + 1) * w, (y + 1) * h))
            out = BytesIO()
            frame.convert("RGB").save(out, "JPEG", quality=88)
            return out.getvalue()
    except (OSError, ValueError, Image.DecompressionBombError):
        return None


async def video_scene_response(session: AsyncSession, media_guid: UUID, position: int):
    """Render a frame after the caller has verified the playback and permissions."""
    paths = (
        await session.scalars(
            select(MediaFile.file_path)
            .where(MediaFile.media_item_guid == media_guid)
            .limit(2)
        )
    ).all()
    # Do not guess the edition when two different cuts are available.
    headers = {"Cache-Control": "private, no-store"}
    if len(paths) == 1:
        frame = await asyncio.to_thread(_video_scene, paths[0], position)
        if frame:
            return Response(frame, media_type="image/jpeg", headers=headers)
    return Response(status_code=204, headers=headers)
