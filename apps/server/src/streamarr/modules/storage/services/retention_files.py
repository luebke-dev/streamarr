"""Constrain favorite cleanup to the exact registered media file, never its folder."""

from __future__ import annotations

import os
import stat
from pathlib import Path

from streamarr.infrastructure.storage.download_paths import is_within_allowed_roots
from streamarr.infrastructure.storage.files import pinned_directory
from streamarr.modules.gaming.services.game_platforms import (
    ROM_EXTENSIONS,
    emulator_file,
    is_non_game_path,
)
from streamarr.modules.libraries.types.book_formats import ALL_EXTENSIONS
from streamarr.modules.libraries.types.video_helpers import VIDEO_EXTENSIONS
from streamarr.modules.media.models.media import MediaFile
from streamarr.modules.music.services.tracks import AUDIO_EXTENSIONS

_EXTENSIONS = {
    "MOVIES": VIDEO_EXTENSIONS,
    "SHOWS": VIDEO_EXTENSIONS,
    "MUSIC": AUDIO_EXTENSIONS,
    "BOOKS": ALL_EXTENSIONS,
    # A playlist/cue sheet may refer to other files. Leave multi-file sets intact.
    "GAMES": ROM_EXTENSIONS - {".m3u", ".cue", ".ccd", ".bin", ".gdi", ".mds"},
}


def eligible_path(file: MediaFile, category: str, roots: list[str]) -> bool:
    path = Path(file.file_path)
    if not path.is_absolute() or str(path) != file.file_path or ".." in path.parts:
        return False
    if path.suffix.lower() not in _EXTENSIONS.get(category, ()):
        return False
    if category == "GAMES" and (
        is_non_game_path(file.file_path)
        or not emulator_file(file.file_path)
        or any(
            part.lower() in {"pc", "saves", "savestates", "states"}
            for part in path.parts[:-1]
        )
    ):
        return False
    for root in roots:
        if root != "/" and path.is_relative_to(root):
            relative = path.relative_to(root)
            return bool(relative.parts) and not any(
                part.startswith(".") for part in relative.parts
            )
    # Some imported files live in a downloader mount until promoted. A manually
    # created entry cannot extend the authority of a library to another mount.
    return (
        file.source_release_guid is not None
        and not any(part.startswith(".") for part in path.parts)
        and is_within_allowed_roots(file.file_path)
    )


def file_identity(parent: int, name: str) -> dict[str, int] | None:
    info = os.stat(name, dir_fd=parent, follow_symlinks=False)
    if not stat.S_ISREG(info.st_mode) or info.st_size <= 0:
        return None
    return {
        "filesystem_device": info.st_dev,
        "filesystem_inode": info.st_ino,
        "file_size": info.st_size,
        "modified_ns": info.st_mtime_ns,
        "changed_ns": info.st_ctime_ns,
    }


def matches_registration(file: MediaFile, identity: dict[str, int]) -> bool:
    return all(
        getattr(file, key) is None or getattr(file, key) == identity.get(key)
        for key in ("filesystem_device", "filesystem_inode", "file_size", "modified_ns")
    )


def inspect_source(path: Path) -> dict[str, int] | None:
    try:
        with pinned_directory(path.parent) as parent:
            return file_identity(parent, path.name)
    except (OSError, ValueError):
        return None


def remove_source(path: Path, expected: dict[str, int]) -> None:
    """Re-open every component without following links and compare under the same dirfd."""
    with pinned_directory(path.parent) as parent:
        if not expected or file_identity(parent, path.name) != expected:
            raise OSError("The marked media file changed")
        os.unlink(path.name, dir_fd=parent)
