"""Music library plugin."""

import asyncio
import logging
from pathlib import Path
from typing import Any

from streamarr.modules.libraries.services.library_paths import library_file_stats
from streamarr.modules.libraries.types.base import LibraryBase
from streamarr.modules.libraries.types.quality import parse_quality
from streamarr.modules.music.services.tracks import AUDIO_EXTENSIONS, track_from_path

logger = logging.getLogger(__name__)


class MusicLibraryPlugin(LibraryBase):
    """Plugin for managing music libraries."""

    def get_name(self) -> str:
        return "Music Library"

    def get_library_type(self) -> str:
        return "MUSIC"

    def get_media_item_types(self) -> list[dict[str, Any]]:
        return [
            {"name": "ARTISTS", "label": "Artist", "parent_type": None},
            {"name": "ALBUMS", "label": "Album", "parent_type": "ARTISTS"},
            {"name": "SONGS", "label": "Song", "parent_type": "ALBUMS"},
        ]

    async def get_default_path(self) -> str:
        return "/library/music"

    async def get_library_stats(self, path: str) -> dict[str, Any]:
        return await asyncio.to_thread(
            library_file_stats,
            path,
            AUDIO_EXTENSIONS,
            directory_counts=("artist_count", "album_count"),
        )

    async def scan_library(self, path: str) -> list[dict[str, Any]]:
        return await asyncio.to_thread(self._scan_tracks, Path(path))

    @staticmethod
    def _scan_tracks(root: Path) -> list[dict[str, Any]]:
        """Discover Artist/Album/Track layouts for periodic reconciliation."""
        items = []
        for file_path in sorted(root.rglob("*")):
            if file_path.suffix.lower() in AUDIO_EXTENSIONS and file_path.is_file():
                stat = file_path.stat()
                items.append(
                    {
                        **track_from_path(file_path, root),
                        "media_type": "SONGS",
                        "path": str(file_path),
                        "name": file_path.name,
                        "size": stat.st_size,
                        "format": file_path.suffix.lstrip("."),
                    }
                )
        return items

    async def extract_release_metadata(self, release_title: str) -> dict[str, Any]:
        from streamarr.modules.acquisition.parsers.release_parser import ReleaseParser

        parsed = ReleaseParser.parse_music_release(release_title)
        rate = (parsed.bitrate or "").removesuffix("kbps")
        return {
            "original_title": release_title,
            "artist": parsed.artist,
            "title": parsed.title,
            "format": parsed.audio_format,
            "bitrate": int(rate) if rate.isdecimal() else None,
            "year": parsed.year,
        }

    async def score_release(
        self, metadata: dict[str, Any], preferences: dict[str, Any] | None = None
    ) -> float:
        """Use the same audio ladder as explicit profiles and upgrade checks."""
        quality = parse_quality(metadata, media_type=self.get_library_type())
        codec = metadata.get("format")
        return self._finalize_release_score(
            50.0 + 10 * quality.rank,
            metadata,
            preferences,
            "",
            [codec] if codec else [],
        )

    async def handle_completed_download(
        self,
        *,
        download_context: dict[str, Any],
        files: list[Path],
        db: Any,
    ) -> dict[str, Any]:
        from streamarr.modules.libraries.services.music_import import import_tracks

        return await import_tracks(db, self, download_context, files)

    async def promote_to_library(self, media_file, db):
        from streamarr.modules.libraries.services.music_import import promote_track

        return await promote_track(db, self, media_file)

    def get_settings_schema(self) -> dict[str, Any]:
        return {
            "enable_library": {"default": True, "key": "enabled"},
            "library_path": {"default": "/library/music"},
            "enable_on_demand_downloads": {"default": True},
            "enable_prefetch_downloads": {"default": False},
            "download_rules": {"default": []},
            "on_demand_rules": {"default": []},
        }
