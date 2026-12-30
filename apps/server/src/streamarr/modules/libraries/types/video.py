"""Release selection and scanning shared by movie and episode libraries."""

import asyncio
from typing import Any

from streamarr.modules.acquisition.parsers.release_parser import ReleaseParser
from streamarr.modules.libraries.services.library_placement import promote_file
from streamarr.modules.libraries.types.base import LibraryBase, probe_video_file
from streamarr.modules.libraries.types.video_helpers import (
    VIDEO_EXTENSIONS,
    scan_video_files,
)
from streamarr.modules.libraries.types.video_scoring import video_score
from streamarr.modules.media.models.media import MediaFile, MediaItem
from streamarr.shared.extra_data import load_json_object


class VideoLibrary(LibraryBase):
    async def get_supported_extensions(self) -> list[str]:
        return sorted(VIDEO_EXTENSIONS)

    async def scan_library(self, path: str) -> list[dict[str, Any]]:
        files = await asyncio.to_thread(scan_video_files, path)
        for info in files:
            info.update(await self.extract_metadata_from_filename(info["filename"]))
        return files

    async def get_metadata_provider(self) -> str:
        return "tmdb"

    async def probe_media_file(self, file_path: str) -> dict[str, Any]:
        return await probe_video_file(file_path)

    async def extract_release_metadata(self, release_title: str) -> dict[str, Any]:
        """Keep unknown stream fields absent and explicit flags boolean."""
        proper, repack = ReleaseParser.has_proper_or_repack(release_title)
        metadata: dict[str, Any] = {
            "original_title": release_title,
            "is_hdr": ReleaseParser.has_hdr(release_title),
            "is_dolby_vision": ReleaseParser.has_dolby_vision(release_title),
            "is_remux": ReleaseParser.is_remux(release_title),
            "is_proper": proper,
            "is_repack": repack,
            "is_low_quality": ReleaseParser.is_low_quality(release_title),
        }
        if resolution := ReleaseParser.extract_resolution(release_title):
            metadata["resolution"] = metadata["quality"] = resolution
        if source := ReleaseParser.extract_source(release_title):
            metadata["source"] = source
        if codec := ReleaseParser.extract_video_codec(release_title):
            metadata["video_codec"] = codec
        if audio := ReleaseParser.extract_audio_codec(release_title):
            metadata["audio_codecs"] = audio
            metadata["audio_codec"] = audio[0]
        if languages := ReleaseParser.extract_languages(release_title):
            metadata["languages"] = languages
        if channels := ReleaseParser.extract_audio_channels(release_title):
            metadata["audio_channels"] = channels
        if group := ReleaseParser.extract_release_group(release_title):
            metadata["release_group"] = group
        if container := ReleaseParser.extract_container(release_title):
            metadata["container"] = container
        return metadata

    async def score_release(
        self, metadata: dict[str, Any], preferences: dict[str, Any] | None = None
    ) -> float:
        score = video_score(self.get_library_type().lower(), metadata, preferences)
        if score is None:
            return 0.0
        return self._finalize_release_score(
            score,
            metadata,
            preferences,
            metadata.get("video_codec", "").lower(),
            metadata.get("audio_codecs", []),
        )

    async def _video_folder(self, db, item: MediaItem) -> tuple[str, dict[str, Any]]:
        ids = {ext.provider: ext.external_id for ext in item.external_ids}
        info = {
            "title": item.title,
            "year": item.release_date.year if item.release_date else None,
            "tmdb_id": ids.get("tmdb"),
            "imdb_id": ids.get("imdb"),
            "tvdb_id": ids.get("tvdb"),
        }
        folder = await self.suggest_folder_name(
            media_info=info,
            tmdb_id=ids.get("tmdb"),
            imdb_id=ids.get("imdb"),
            db=db,
        )
        return folder, info

    async def _place_video(
        self, db, media_file: MediaFile, folders: tuple[str, ...], info: dict[str, Any]
    ) -> dict[str, Any]:
        stem = await self.suggest_file_name(
            media_info=info,
            probe_data=load_json_object(media_file.probe_data) or None,
            release_group=None,
            db=db,
        )
        return await promote_file(db, self, media_file, folders, stem)
