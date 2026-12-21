"""Canonical parsing of per-library roots and processing options."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import uuid
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


def parse_library_settings(raw_settings: object) -> dict[str, Any]:
    if not raw_settings:
        return {}
    if isinstance(raw_settings, dict):
        return dict(raw_settings)
    if isinstance(raw_settings, str):
        try:
            parsed = json.loads(raw_settings)
        except json.JSONDecodeError:
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


async def library_root_paths(library: object) -> list[str]:
    """Return normalized, de-duplicated physical roots for a library."""
    settings = parse_library_settings(getattr(library, "settings", None))
    candidates = [str(getattr(library, "path", ""))]
    media_folders = settings.get("media_folders")
    if isinstance(media_folders, list):
        candidates.extend(str(path) for path in media_folders if path)

    return await asyncio.to_thread(_resolve_roots, candidates)


def _resolve_roots(candidates: list[str]) -> list[str]:
    roots: list[str] = []
    seen: set[str] = set()
    for candidate in candidates:
        if not candidate:
            continue
        normalized = str(Path(candidate).expanduser().resolve(strict=False))
        if normalized in seen:
            continue
        seen.add(normalized)
        roots.append(normalized)
    return roots


def library_processing_options(library: object) -> dict[str, Any]:
    settings = parse_library_settings(getattr(library, "settings", None))
    options = settings.get("options")
    return dict(options) if isinstance(options, dict) else {}


def validate_library_path(path: str) -> bool:
    """Validate that a library path exists as a dir or can be created below its parent."""
    try:
        path_obj = Path(path)
        if path_obj.exists():
            return path_obj.is_dir()
        return path_obj.parent.exists() and os.access(path_obj.parent, os.W_OK)
    except OSError as e:
        logger.error("Error validating library path %s: %s", path, e)
        return False


def library_file_stats(
    path: str,
    extensions: set[str],
    *,
    directory_counts: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Collect file sizes, types and optional per-depth folder counts in one walk."""
    root = Path(path)
    stats: dict[str, Any] = {
        "path": path,
        "file_count": 0,
        "total_size": 0,
        "file_types": {},
        **dict.fromkeys(directory_counts, 0),
    }
    counts = stats["file_types"]
    try:
        for entry in root.rglob("*"):
            depth = len(entry.parts) - len(root.parts)
            if depth <= len(directory_counts) and entry.is_dir():
                stats[directory_counts[depth - 1]] += 1
                continue
            suffix = entry.suffix.lower()
            if suffix not in extensions or not entry.is_file():
                continue
            stats["total_size"] += entry.stat().st_size
            stats["file_count"] += 1
            counts[suffix] = counts.get(suffix, 0) + 1
    except OSError as exc:
        logger.error("Error reading library stats for %s: %s", path, exc)
    return stats


def place(src: Path, dest: Path, link: bool) -> Path:
    """Never overwrite the existing version, even when both names are identical."""
    if dest.exists():
        dest = dest.with_name(f"{dest.stem}.{uuid.uuid4().hex[:12]}{dest.suffix}")
    if link:
        try:
            os.link(src, dest)
            return dest
        except FileExistsError:
            raise
        except OSError:
            pass  # cross-filesystem or mount without hardlinks
    tmp = dest.with_name(f".{uuid.uuid4().hex}.part")
    try:
        shutil.copy2(src, tmp)
        if dest.exists():
            raise FileExistsError(dest)
        os.replace(tmp, dest)
        return dest
    finally:
        tmp.unlink(missing_ok=True)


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
