"""Music library plugin."""

import asyncio
import json
import logging
import os
import re
import shutil
import uuid
from pathlib import Path
from typing import Any

from streamarr.modules.libraries.services.library_paths import library_file_stats
from streamarr.modules.libraries.types.base import LibraryBase

logger = logging.getLogger(__name__)


_AUDIO_EXTENSIONS = {
    ".mp3",
    ".flac",
    ".m4a",
    ".aac",
    ".ogg",
    ".opus",
    ".wav",
    ".wma",
    ".ape",
    ".alac",
}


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
            _AUDIO_EXTENSIONS,
            directory_counts=("artist_count", "album_count"),
        )

    async def scan_library(self, path: str) -> list[dict[str, Any]]:
        return await asyncio.to_thread(self._scan_tracks, Path(path))

    @staticmethod
    def _scan_tracks(root: Path) -> list[dict[str, Any]]:
        """Discover Artist/Album/Track layouts for periodic reconciliation."""
        items = []
        for file_path in sorted(root.rglob("*")):
            if file_path.suffix.lower() in _AUDIO_EXTENSIONS and file_path.is_file():
                stat = file_path.stat()
                relative = file_path.relative_to(root)
                artist = (
                    relative.parts[0] if len(relative.parts) >= 3 else "Unknown Artist"
                )
                album = (
                    relative.parts[1] if len(relative.parts) >= 3 else "Unknown Album"
                )
                track_match = re.match(r"^(\d+)", file_path.stem)
                title = re.sub(r"^\d+(?:-\d+)?\s*[-._ ]+\s*", "", file_path.stem)
                items.append(
                    {
                        "title": title or file_path.stem,
                        "media_type": "SONGS",
                        "artist": artist,
                        "album": album,
                        "track": int(track_match.group(1)) if track_match else None,
                        "path": str(file_path),
                        "name": file_path.name,
                        "size": stat.st_size,
                        "format": file_path.suffix.lstrip("."),
                    }
                )
        return items

    async def handle_completed_download(
        self,
        *,
        download_context: dict[str, Any],
        files: list[Path],
        db: Any,
    ) -> dict[str, Any]:
        """Import completed music download into the library."""
        from streamarr.modules.media.models.media import (
            AvailabilityStatus,
            MediaFile,
            MediaItem,
        )

        media_item = download_context["media_item"]

        # Navigate the hierarchy: Song -> Album -> Artist
        album = None
        artist = None
        if media_item.parent_guid:
            album = await db.get(MediaItem, media_item.parent_guid)
            if album and album.parent_guid:
                artist = await db.get(MediaItem, album.parent_guid)

        artist_name = self._sanitize_path(artist.title) if artist else "Unknown Artist"
        album_name = self._sanitize_path(album.title) if album else "Unknown Album"
        track_number = media_item.sequence_number or 0

        # Parse disc_number from extra_data for multi-disc albums
        disc_number = 1
        if media_item.extra_data:
            try:
                ed = (
                    json.loads(media_item.extra_data)
                    if isinstance(media_item.extra_data, str)
                    else media_item.extra_data
                )
                disc_number = ed.get("disc_number", 1)
            except (json.JSONDecodeError, TypeError):
                pass

        library_path = await self.get_default_path()
        dest_folder = f"{library_path}/{artist_name}/{album_name}"
        await asyncio.to_thread(os.makedirs, dest_folder, exist_ok=True)

        files_imported = 0
        for file in files:
            extension = file.suffix
            song_title = self._sanitize_path(media_item.title)
            if track_number:
                if disc_number > 1:
                    new_file_name = f"{disc_number}-{track_number:02d} - {song_title}"
                else:
                    new_file_name = f"{track_number:02d} - {song_title}"
            else:
                new_file_name = song_title

            new_file_path = f"{dest_folder}/{new_file_name}{extension}"
            await asyncio.to_thread(shutil.copy2, str(file), new_file_path)

            probe_data = await self.probe_media_file(new_file_path)

            file_size = await asyncio.to_thread(os.path.getsize, new_file_path)
            duration = None
            bitrate = None
            if probe_data:
                fmt = probe_data.get("format", {})
                duration = fmt.get("duration")
                if duration is not None:
                    try:
                        duration = float(duration)
                    except (TypeError, ValueError):
                        duration = None
                bitrate = fmt.get("bit_rate")
                if bitrate is not None:
                    try:
                        bitrate = int(bitrate)
                    except (TypeError, ValueError):
                        bitrate = None

            media_file = MediaFile(
                guid=uuid.uuid4(),
                media_item_guid=media_item.guid,
                file_path=new_file_path,
                file_name=f"{new_file_name}{extension}",
                file_size=file_size,
                duration=duration,
                codec=extension.lstrip("."),
                bitrate=bitrate,
                format=extension.lstrip("."),
                probe_data=json.dumps(probe_data) if probe_data else None,
            )
            db.add(media_file)
            await db.commit()
            files_imported += 1
            logger.info(
                "Imported music file: %s -> %s%s", file.name, new_file_name, extension
            )

        if files_imported > 0:
            media_item.availability_status = AvailabilityStatus.AVAILABLE
            await db.commit()

            try:
                from streamarr.infrastructure.messaging.redis_event import (
                    get_redis_event_service,
                )

                redis_service = get_redis_event_service()
                await redis_service.publish_media_item_updated(
                    media_item_id=media_item.guid,
                    update_type="media_available",
                    data={"files_imported": files_imported},
                )
            except Exception as e:
                logger.warning("Failed to publish media_available event: %s", e)

        return {
            "success": files_imported > 0,
            "files_imported": files_imported,
            "song_title": media_item.title,
            **({"error": "No files imported"} if files_imported == 0 else {}),
        }

    @staticmethod
    def _sanitize_path(name: str) -> str:
        """Remove characters that are unsafe for file/directory names."""
        return "".join(c for c in name if c not in r'<>:"/\|?*').strip(". ")

    def get_settings_schema(self) -> dict[str, Any]:
        return {
            "enable_library": {"default": True, "key": "enabled"},
            "library_path": {"default": "/library/music"},
            "enable_on_demand_downloads": {"default": True},
            "enable_prefetch_downloads": {"default": False},
            "download_rules": {"default": []},
            "on_demand_rules": {"default": []},
        }
