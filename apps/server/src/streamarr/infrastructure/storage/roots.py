"""Filesystem confinement for the superuser file-browsing/backup endpoints.

The admin directory-browser and media-manifest copy endpoints resolve
caller-supplied paths and read/stat/copy them. They are superuser-gated, but
without an allowlist a single stolen/tricked admin request can read any file on
the host (``/etc/shadow`` …). Confine every such operation to the configured
media/download/temp roots.

``is_within_allowed`` also accepts *ancestors* of an allowed root so the picker
UI can still navigate the tree down toward a configured root (e.g. list ``/`` or
``/library`` on the way to ``/library/movies``); it never accepts sibling
branches such as ``/etc``, so file *contents* outside the media roots stay
unreadable.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from fastapi import HTTPException, status

from streamarr.infrastructure.storage import HLS_ROOT
from streamarr.modules.settings.services.store import SettingsService

# The admin path inspector and confinement checks share one set of settings.
_STORAGE_PATHS = {
    "downloads": ("downloads.path", "/downloads"),
    "movies_library": ("plugin.movies.library_path", "/library/movies"),
    "shows_library": ("plugin.shows.library_path", "/library/shows"),
    "music_library": ("plugin.music.library_path", "/library/music"),
    "books_library": ("plugin.books.library_path", "/library/books"),
    "games_library": ("plugin.games.library_path", "/library/games"),
    "subtitle_fallback_font": ("subtitles.fallback_font_path", None),
}


async def configured_paths(service: SettingsService) -> dict[str, str]:
    """Fetch once. An explicitly empty setting must not authorize its default."""
    missing = object()
    values = await service.get_many(
        [key for key, _ in _STORAGE_PATHS.values()], default=missing
    )
    paths: dict[str, str] = {}
    for name, (key, default) in _STORAGE_PATHS.items():
        value = values.get(key, missing)
        if value is missing:
            value = default
        if value:
            paths[name] = value
    paths["transcoding_temp"] = str(HLS_ROOT)
    return paths


def _resolve_roots(paths: dict[str, str]) -> list[Path]:
    roots = []
    for name, value in paths.items():
        path = Path(value).expanduser().resolve()
        roots.append(path.parent if name == "subtitle_fallback_font" else path)
    return list(dict.fromkeys(roots))


async def get_allowed_roots(settings_service: SettingsService) -> list[Path]:
    """Return the resolved set of directories admins may browse/operate within."""
    return await asyncio.to_thread(_resolve_roots, await configured_paths(settings_service))


def is_within_allowed(target: Path, roots: list[Path]) -> bool:
    """True if ``target`` is under, equal to, or an ancestor of an allowed root."""
    for root in roots:
        if (
            target == root
            or target.is_relative_to(root)
            or root.is_relative_to(target)
        ):
            return True
    return False


def is_under_allowed(target: Path, roots: list[Path]) -> bool:
    """True only if ``target`` is equal to or under an allowed root.

    Stricter than ``is_within_allowed`` (no ancestor exception) — used for file
    reads/copies where an ancestor directory must not qualify.
    """
    for root in roots:
        if target == root or target.is_relative_to(root):
            return True
    return False


def assert_within_allowed(target: Path, roots: list[Path]) -> None:
    if not is_within_allowed(target, roots):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Path is outside the configured media/storage roots",
        )
