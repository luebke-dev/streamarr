"""Storage pressure checks shared by the dashboard and all download paths."""

import asyncio
import os
import shutil
from pathlib import Path

from streamarr.infrastructure.storage import HLS_ROOT


def storage_paths() -> dict[str, Path]:
    paths = {
        "cache": Path(
            os.getenv("STREAMARR_ARTWORK_CACHE_DIR", "/cache/artwork")
        ).parent,
        "downloads": Path("/downloads"),
        "usenet_downloads": Path("/usenet-downloads"),
        "torrent_downloads": Path("/torrent-downloads"),
        "ytdlp_downloads": Path("/ytdlp-downloads"),
        "temp": HLS_ROOT,
        "library_games": Path("/library/games"),
        "library_audiobooks": Path("/library/audiobooks"),
        "library_movies": Path("/library/movies"),
        "library_shows": Path("/library/shows"),
        "library_music": Path("/library/music"),
        "library_books": Path("/library/books"),
    }
    return paths


def storage_alerts() -> list[dict]:
    """Fast statfs checks only. Ensure room for database recovery and extraction."""
    alerts: list[dict] = []
    for name, path in storage_paths().items():
        if name.startswith("library_"):
            continue
        try:
            usage = shutil.disk_usage(path)
        except FileNotFoundError:
            # Optional mounts are absent in lightweight installations.
            continue
        except OSError:
            alerts.append({"name": name, "level": "unavailable"})
            continue
        reserve = min(10 * 1024**3, usage.total // 20)
        if usage.free < reserve * 2:
            alerts.append(
                {
                    "name": name,
                    "free": usage.free,
                    "reserve": reserve,
                    "level": "critical" if usage.free < reserve else "warning",
                }
            )
    return alerts


async def download_blockers() -> list[dict]:
    return [
        a for a in await asyncio.to_thread(storage_alerts) if a["level"] != "warning"
    ]
