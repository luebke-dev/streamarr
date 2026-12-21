"""Read local song text only after a listener opens the lyrics sheet."""

from __future__ import annotations

import asyncio
import re
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.computing.services.media_probe import open_regular_file
from streamarr.modules.libraries.models.library import Library
from streamarr.modules.libraries.services.library_paths import safe_library_child_path
from streamarr.modules.media.models.media import MediaFile
from streamarr.modules.music.services.tracks import track_tags
from streamarr.shared.extra_data import load_json_object

_MAX_BYTES = 128 * 1024
_TIMESTAMP = re.compile(r"\[\d{1,4}:[0-5]\d(?:[.:]\d{1,3})?\]")
_EMBEDDED = re.compile(
    r"(?:lyrics|syncedlyrics|unsyncedlyrics|unsynchroni[sz]edlyrics)(?:[.:]?[a-z]{3})?"
)


def _sidecar(root: str | None, filename: str) -> str | None:
    # Registered downloads can live outside the library. Don't inspect
    # their neighbours or accept sidecar names supplied by a media tag.
    if not root or not Path(root).is_absolute():
        return None
    try:
        song = safe_library_child_path(root, filename)
        if song is None or not song.is_file():
            return None
        with open_regular_file(
            song.with_suffix(".lrc"), follow_symlinks=False
        ) as stream:
            raw = stream.read(_MAX_BYTES + 1)
        if len(raw) <= _MAX_BYTES:
            return raw.decode("utf-8-sig").strip() or None
    except (OSError, ValueError, RuntimeError):
        return None
    return None


def _embedded(data: str | None) -> str | None:
    tags = track_tags(load_json_object(data))
    for key, text in tags.items():
        if _EMBEDDED.fullmatch(key) and len(text.encode("utf-8")) <= _MAX_BYTES:
            return text
    return None


async def local_lyrics(db: AsyncSession, guid) -> dict | None:
    """Prefer a same-name LRC over the text in the stored audio probe."""
    files = await db.execute(
        select(Library.path, MediaFile.file_path, MediaFile.probe_data)
        .select_from(MediaFile)
        .outerjoin(Library, Library.guid == MediaFile.library_guid)
        .where(MediaFile.media_item_guid == guid)
        .order_by(MediaFile.created_at.desc(), MediaFile.guid)
        .limit(5)
    )
    for root, path, probe in files:
        text = await asyncio.to_thread(_sidecar, root, path)
        source = "lrc" if text else "embedded"
        if not text:
            text = _embedded(probe)
        if text:
            return {
                "lyrics": text,
                "source": source,
                "synced": bool(_TIMESTAMP.search(text)),
            }
    return None
