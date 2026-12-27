"""Render-context helpers.

A "render context" is a flat dict that condition expressions and
text-element placeholders both read from. Building it once per item
means subsequent template evaluation never has to walk the ORM graph.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from typing import Any
from uuid import UUID

from streamarr.modules.media.models.media import MediaItem


def resolution_label(height: int | None) -> str | None:
    """Map a pixel height to a coarse label ("4K", "1080p", …)."""
    if not height:
        return None
    if height >= 4320:
        return "8K"
    if height >= 2160:
        return "4K"
    if height >= 1440:
        return "1440p"
    if height >= 1080:
        return "1080p"
    if height >= 720:
        return "720p"
    if height >= 480:
        return "480p"
    return "SD"


def series_resolution(heights: Iterable[int | None]) -> tuple[str | None, dict[str, int]]:
    """One selected version per episode. In a tie prefer the lower bucket."""
    counts: Counter[str] = Counter()
    for height in sorted(h for h in heights if h and h > 0):
        if label := resolution_label(height):
            counts[label] += 1
    return (counts.most_common(1)[0][0] if counts else None), dict(counts)


def _media_type_value(item: MediaItem) -> str:
    raw = getattr(item, "media_type", None)
    return getattr(raw, "value", str(raw)) if raw is not None else ""


def _availability_value(item: MediaItem) -> str:
    raw = getattr(item, "availability_status", None)
    return getattr(raw, "value", str(raw)) if raw is not None else ""


def _file_attribute_any(files: list[Any], attr: str) -> set[str]:
    out: set[str] = set()
    for f in files:
        value = getattr(f, attr, None)
        if isinstance(value, str) and value:
            out.add(value.lower())
    return out


def build_render_context(item: MediaItem, *, descendants: list[Any] | None = None) -> dict[str, Any]:
    """Build the per-item context the renderer & condition DSL read.

    Keys are dotted strings — match what conditions store in their JSON.
    Values are primitives or simple containers so the DSL stays trivial.
    """
    files = [*(getattr(item, "files", None) or []), *(descendants or [])]
    sizes = [
        (getattr(f, "height", None) or 0, getattr(f, "width", None) or 0) for f in files
    ]
    if descendants:
        episodes: dict[UUID, tuple[int, int]] = {}
        for file in descendants:
            key = file.media_item_guid
            size = (file.height or 0, file.width or 0)
            episodes[key] = max(episodes.get(key, (0, 0)), size)
        selected, _ = series_resolution(h for h, _ in episodes.values())
        if selected:
            sizes = [size for size in episodes.values() if resolution_label(size[0]) == selected]
    height, width = max(sizes, default=(0, 0))
    return {
        # Identity / classification
        "media_type": _media_type_value(item),
        "min_age": getattr(item, "min_age", None),
        "availability": _availability_value(item),
        # Release info
        "year": (
            item.release_date.year
            if getattr(item, "release_date", None) is not None
            else None
        ),
        "title": getattr(item, "title", "") or "",
        # Genres (lowercased for case-insensitive matches)
        "genres": [g.name.lower() for g in (getattr(item, "genres", None) or [])],
        # Resolution & codecs read from MediaFile rows
        "resolution.height": height,
        "resolution.width": width,
        "resolution.label": resolution_label(height) or "",
        "codecs.video": list(_file_attribute_any(files, "codec")),
        "codecs.audio": list(_file_attribute_any(files, "audio_codec")),
        "has_files": bool(files),
    }
