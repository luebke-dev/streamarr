"""Trickplay sprite cache.

Sprites used to be generated per *streaming session* into ``/temp``, so every
play of the same file paid for the same sheets again and they vanished with the
session. They are cached per *source file* instead: the key is derived from the
file path, so any session playing that file reuses them, and they are dropped
together with the file they describe (see :func:`purge`).

A sheet is only trusted once the generator has written the ``.complete`` marker
— an interrupted run leaves a partial set of sheets behind, and reusing that
would leave the tail of the seek bar blank forever.
"""

import hashlib
import logging
import os
import shutil
import time
from collections.abc import Iterable
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

#: Written by Coordinator after FFmpeg exits successfully.
COMPLETE_MARKER = ".complete"

SPRITE_GLOB = "sprite_*.webp"

#: Sprites cost roughly 2 MB per hour of runtime, so the default holds on the
#: order of a thousand feature-length films — a single film can never come close
#: to filling it. Configurable in the admin transcoding settings; 0 = unlimited.
DEFAULT_MAX_CACHE_GB = 5.0

#: Entries touched more recently than this are never evicted: they belong to a
#: running playback (or a generator still writing sheets), and pulling those out
#: from under it would blank the seek bar mid-film.
EVICTION_GRACE_SECONDS = 3600


def bytes_for_gb(limit_gb: float | None) -> int:
    """Turn the configured budget into bytes. 0 (or negative) means unlimited."""
    if limit_gb is None:
        limit_gb = DEFAULT_MAX_CACHE_GB
    try:
        return max(0, int(float(limit_gb) * 1024**3))
    except (TypeError, ValueError):
        logger.warning("Invalid trickplay cache budget %r, using default", limit_gb)
        return int(DEFAULT_MAX_CACHE_GB * 1024**3)


def cache_key(file_path: str, *, require_source: bool = False) -> str:
    """Content-versioned per-file cache key.

    Derived from the path rather than the media-file GUID so that the cache can
    be located (and purged) by callers that only hold a path — every deletion
    site does, not all of them hold the row.
    """
    path = Path(file_path).resolve(strict=require_source)
    try:
        stat = path.stat()
        return version_key(path, stat.st_size, stat.st_mtime_ns)
    except OSError:
        if require_source:
            raise
        return hashlib.sha256(str(path).encode()).hexdigest()[:32]


def version_key(path: Path, size: int, modified_ns: int) -> str:
    """The same identity can be retained once the source has gone offline."""
    return hashlib.sha256(f"{path}:{size}:{modified_ns}".encode()).hexdigest()[:32]


def chapters_from_probe(probe_data: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Normalize chapters produced by the canonical ffprobe pipeline."""
    chapters: list[dict[str, Any]] = []
    raw = (probe_data or {}).get("chapters")
    if not isinstance(raw, list):
        return []
    for index, chapter in enumerate(raw):
        try:
            start = float(chapter.get("start_time", 0))
            end = float(chapter["end_time"]) if chapter.get("end_time") else None
        except (AttributeError, KeyError, TypeError, ValueError):
            continue
        tags = chapter.get("tags")
        title = tags.get("title") if isinstance(tags, dict) else None
        chapters.append(
            {
                "title": title or f"Chapter {index + 1}",
                "start_seconds": start,
                "end_seconds": end,
            }
        )
    return chapters


def _root() -> Path:
    """Cache root as this process can see it."""
    if os.path.exists("/.dockerenv"):
        return Path("/cache/trickplay")

    return Path(os.getenv("STREAMARR_DATA_HOST", "./data")) / "cache/trickplay"


def cache_dir(file_path: str) -> Path:
    """Directory holding the sprite sheets for ``file_path``."""
    return _root() / cache_key(file_path)


def host_cache_dir(file_path: str, data_root: str) -> str:
    """The same directory as the Docker daemon sees it (for sibling binds)."""
    return f"{data_root}/cache/trickplay/{cache_key(file_path)}"


def sprites(file_path: str) -> list[Path]:
    """Sorted sprite sheets for ``file_path`` (empty when none were generated)."""
    directory = cache_dir(file_path)
    if not directory.is_dir():
        return []
    return sorted(directory.glob(SPRITE_GLOB))


def is_complete(file_path: str) -> bool:
    """True when a finished set of sheets is cached for ``file_path``."""
    directory = cache_dir(file_path)
    return (directory / COMPLETE_MARKER).exists() and bool(sprites(file_path))


def purge(file_path: str) -> bool:
    """Drop the cached sheets for ``file_path``. Safe to call for unknown files."""
    directory = cache_dir(file_path)
    if not directory.is_dir():
        return False
    try:
        shutil.rmtree(directory)
        logger.info("Dropped trickplay cache for %s", file_path)
        return True
    except OSError as e:
        logger.warning("Failed to drop trickplay cache %s: %s", directory, e)
        return False


def mark_used(file_path: str) -> None:
    """Stamp an entry as used, so eviction can order by last playback.

    Read access alone is not a reliable signal — most filesystems are mounted
    with ``relatime`` — so a cache hit says so explicitly.
    """
    directory = cache_dir(file_path)
    try:
        os.utime(directory)
    except OSError:
        pass


def _entry_size(directory: Path) -> int:
    return sum(f.stat().st_size for f in directory.glob("*") if f.is_file())


def enforce_size_limit(
    max_bytes: int,
    *,
    now: float | None = None,
    retained: frozenset[str] = frozenset(),
) -> dict[str, int]:
    """Evict least-recently-used entries until the cache fits its budget.

    Only finished entries are candidates, and only ones that have been idle for
    :data:`EVICTION_GRACE_SECONDS` — evicting a film that is being watched (or
    still being generated) would blank its seek bar half-way through.
    """
    result = {"entries": 0, "bytes_before": 0, "deleted": 0, "bytes_freed": 0}

    budget = max_bytes
    root = _root()
    if not root.is_dir():
        return result

    now = now if now is not None else time.time()
    entries = []
    for entry in root.iterdir():
        if entry.name in retained or not entry.is_dir():
            continue
        try:
            size = _entry_size(entry)
            used_at = entry.stat().st_mtime
        except OSError:
            continue
        result["entries"] += 1
        result["bytes_before"] += size
        entries.append((used_at, size, entry))

    if not budget or result["bytes_before"] <= budget:
        return result

    total = result["bytes_before"]
    for used_at, size, entry in sorted(entries):  # oldest use first
        if total <= budget:
            break
        if now - used_at < EVICTION_GRACE_SECONDS:
            continue
        if not (entry / COMPLETE_MARKER).exists():
            continue
        try:
            shutil.rmtree(entry)
        except OSError as e:
            logger.warning("Failed to evict trickplay cache %s: %s", entry, e)
            continue
        total -= size
        result["deleted"] += 1
        result["bytes_freed"] += size

    if total > budget:
        logger.info(
            "Trickplay cache still above its %.1f GB budget: everything left is "
            "in use or still generating.",
            budget / 1024**3,
        )
    if result["deleted"]:
        logger.info(
            "Evicted %s trickplay cache entries (%.1f MB) to stay under %.1f GB",
            result["deleted"],
            result["bytes_freed"] / 1_048_576,
            budget / 1024**3,
        )
    return result


def purge_orphans(
    known_paths: Iterable[str], *, retained: frozenset[str] = frozenset()
) -> dict[str, int]:
    """Drop cache entries that no longer belong to any known media file.

    Deleting a file drops its sprites right away (see :func:`purge`); this
    catches the entries no deletion hook ever sees — a file moved or renamed
    outside the app, or one removed while the backend was down. The key is
    derived from the path, so those entries are simply no longer claimed by
    anybody.

    Args:
        known_paths: Every media file path currently in the library.
    """
    result = {"scanned": 0, "deleted": 0, "bytes_freed": 0, "failed": 0}

    root = _root()
    if not root.is_dir():
        return result

    entries = [
        entry
        for entry in root.iterdir()
        if len(entry.name) == 32
        and all(c in "0123456789abcdef" for c in entry.name)
        and not entry.is_symlink()
        and entry.is_dir()
    ]
    if not entries:
        return result

    # A missing mount changes stat-based cache keys. Establish the entire
    # keep-set before deleting anything, even when only one library is offline.
    try:
        keep = {cache_key(path, require_source=True) for path in known_paths if path}
    except (OSError, RuntimeError, ValueError):
        logger.warning("Postponing trickplay cleanup because a source is unavailable")
        result["deferred"] = 1
        return result

    for entry in entries:
        result["scanned"] += 1
        if entry.name in keep or entry.name in retained:
            continue
        try:
            size = sum(f.stat().st_size for f in entry.glob("*") if f.is_file())
            shutil.rmtree(entry)
            result["deleted"] += 1
            result["bytes_freed"] += size
        except OSError as e:
            result["failed"] += 1
            logger.warning("Failed to drop orphaned trickplay cache %s: %s", entry, e)

    if result["deleted"]:
        logger.info(
            "Dropped %s orphaned trickplay cache entries (%.1f MB)",
            result["deleted"],
            result["bytes_freed"] / 1_048_576,
        )
    return result
