"""Shared helpers for video library plugins."""

from __future__ import annotations

import logging
import stat
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

VIDEO_EXTENSIONS = {
    ".mkv",
    ".mp4",
    ".avi",
    ".mov",
    ".m4v",
    ".wmv",
    ".flv",
    ".webm",
    ".mpg",
    ".mpeg",
}


def safe_library_child_path(root: str | Path, *parts: str | Path) -> Path | None:
    """Resolve a path under a library root and reject path traversal."""
    library_root = Path(root).resolve()
    candidate = library_root
    for part in parts:
        candidate = candidate / part
    resolved = candidate.resolve()
    if not resolved.is_relative_to(library_root):
        return None
    return resolved


def scan_video_files(path: str) -> list[dict[str, Any]]:
    """Read directory entries and sizes in the same worker thread."""
    files = []
    try:
        for entry in Path(path).rglob("*"):
            ext = entry.suffix.lower()
            if ext not in VIDEO_EXTENSIONS:
                continue
            try:
                info = entry.stat()
            except FileNotFoundError:
                continue
            if stat.S_ISREG(info.st_mode):
                files.append(
                    {
                        "path": str(entry),
                        "filename": entry.name,
                        "size": info.st_size,
                        "extension": ext,
                    }
                )
    except OSError as exc:
        logger.error("Error scanning video library %s: %s", path, exc)
    return files


def valid_video_file(path: Path, minimum_mib: int) -> bool:
    """Check the format, type and sample size threshold with a single stat."""
    if path.suffix.lower() not in VIDEO_EXTENSIONS:
        return False
    try:
        info = path.stat()
    except OSError:
        return False
    return stat.S_ISREG(info.st_mode) and info.st_size >= minimum_mib * 1024 * 1024
