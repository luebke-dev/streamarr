"""Build selectable stream and quality options for media playback."""

from __future__ import annotations

import json
import logging
from urllib.parse import quote

from streamarr.modules.acquisition.parsers.release_parser import ReleaseParser
from streamarr.modules.libraries.types.base import structure_probe_data
from streamarr.modules.media.models.media import MediaFile, MediaItem
from streamarr.modules.transcoding.formats import (
    display_quality,
    nominal_height,
    resolution_label,
)
from streamarr.shared.extra_data import load_extra_data

logger = logging.getLogger(__name__)

_TRANSCODE_HEIGHTS = (2160, 1080, 720, 480)


def _file_height(file: MediaFile) -> int:
    if file.height:
        return nominal_height(file.height, file.width)
    hint = file.quality or ""
    for height in _TRANSCODE_HEIGHTS:
        if str(height) in hint or resolution_label(height) == hint:
            return height
    return 0


class MediaStreamOptionsService:
    """Pure builder for stream-selection API payloads."""

    def build_options(self, media_item: MediaItem, selected: MediaFile | None = None) -> dict:
        primary_file = selected or self._primary_file(media_item)
        audio_streams, subtitle_streams = self._embedded_streams(primary_file)
        subtitle_streams.extend(self._managed_subtitle_streams(media_item))

        quality_options = self._quality_options(media_item, primary_file)
        return {
            "audio_streams": audio_streams,
            "subtitle_streams": subtitle_streams,
            "quality_options": quality_options,
        }

    def _embedded_streams(self, primary_file) -> tuple[list[dict], list[dict]]:
        if not primary_file or not primary_file.probe_data:
            return [], []

        try:
            probe_data = self._normalized_probe_data(primary_file.probe_data)
        except json.JSONDecodeError:
            logger.warning("Failed to parse probe_data for file %s", primary_file.guid)
            return [], []

        audio_streams = [
            {
                "index": stream.get("index"),
                "language": stream.get("language") or "unknown",
                "title": stream.get("title"),
                "codec_name": stream.get("codec_name"),
                "channels": stream.get("channels"),
                "sample_rate": stream.get("sample_rate"),
                "bit_rate": stream.get("bit_rate"),
                "stream_index": audio_index,
            }
            for audio_index, stream in enumerate(probe_data.get("audio_streams", []))
        ]
        subtitle_streams = [
            {
                "index": stream.get("index"),
                "language": stream.get("language") or "unknown",
                "title": stream.get("title"),
                "codec_name": stream.get("codec_name"),
                "format": stream.get("codec_name"),
                "forced": stream.get("forced", False),
                "default": stream.get("default", False),
                "stream_index": subtitle_index,
                "source": "embedded",
                "url": None,
                "content_url": None,
            }
            for subtitle_index, stream in enumerate(
                probe_data.get("subtitle_streams", [])
            )
        ]
        return audio_streams, subtitle_streams

    def _normalized_probe_data(self, raw_probe_data: str) -> dict:
        probe_data = json.loads(raw_probe_data)
        if "video_streams" in probe_data or "audio_streams" in probe_data:
            return probe_data

        if "streams" in probe_data:
            return structure_probe_data(probe_data)

        if not (probe_data.get("audio_codec") or probe_data.get("video_codec")):
            return probe_data

        normalized: dict = {
            "format": {},
            "video_streams": [],
            "audio_streams": [],
            "subtitle_streams": [],
        }
        if probe_data.get("audio_codec"):
            normalized["audio_streams"].append(
                {
                    "index": 0,
                    "codec_name": probe_data["audio_codec"],
                    "language": "unknown",
                    "title": None,
                    "channels": self._legacy_audio_channels(
                        probe_data.get("audio_channels", "")
                    ),
                    "sample_rate": None,
                    "bit_rate": None,
                }
            )
        return normalized

    @staticmethod
    def _legacy_audio_channels(value) -> int | None:
        if not value:
            return None
        try:
            return int(float(value) + 0.5)
        except (ValueError, TypeError):
            return None

    def _quality_options(
        self, media_item: MediaItem, selected: MediaFile | None
    ) -> list[dict]:
        quality_options = [
            self._file_quality_option(file, selected is not None and file.guid == selected.guid)
            for file in media_item.files or []
        ]
        max_file_height = max((opt["height"] for opt in quality_options), default=0)
        existing_heights = {opt["height"] for opt in quality_options}

        quality_options.extend(
            self._transcode_quality_options(max_file_height, existing_heights)
        )
        quality_options.extend(
            self._release_quality_options(
                media_item,
                max_file_height=max_file_height,
                existing_heights=existing_heights,
            )
        )
        quality_options.sort(key=lambda opt: opt["height"], reverse=True)
        return quality_options

    @staticmethod
    def _primary_file(media_item: MediaItem):
        return max(media_item.files or [], key=_file_height, default=None)

    @staticmethod
    def _file_quality_option(file, is_current: bool) -> dict:
        height = _file_height(file)
        return {
            "label": resolution_label(height) or file.quality or "Unknown",
            "height": height,
            "quality": display_quality(file.quality, file.height, file.width),
            "file_guid": str(file.guid),
            "release_guid": None,
            "is_downloaded": True,
            "is_available": True,
            "is_current": is_current,
            "source": "file",
        }

    @staticmethod
    def _transcode_quality_options(
        max_file_height: int,
        existing_heights: set[int],
    ) -> list[dict]:
        options = []
        for height in _TRANSCODE_HEIGHTS:
            if height < max_file_height and height not in existing_heights:
                label = resolution_label(height)
                options.append(
                    {
                        "label": label,
                        "height": height,
                        "quality": label,
                        "file_guid": None,
                        "release_guid": None,
                        "is_downloaded": False,
                        "is_available": True,
                        "is_current": False,
                        "source": "transcode",
                    }
                )
                existing_heights.add(height)
        return options

    def _release_quality_options(
        self,
        media_item: MediaItem,
        *,
        max_file_height: int,
        existing_heights: set[int],
    ) -> list[dict]:
        options = []
        for release in media_item.releases or []:
            release_height = ReleaseParser.release_height(release)
            if (
                release_height
                and release_height > max_file_height
                and release_height not in existing_heights
            ):
                label = resolution_label(release_height)
                options.append(
                    {
                        "label": label,
                        "height": release_height,
                        "quality": label,
                        "file_guid": None,
                        "release_guid": str(release.guid),
                        "is_downloaded": False,
                        "is_available": False,
                        "is_current": False,
                        "source": "release",
                    }
                )
                existing_heights.add(release_height)
        return options

    @staticmethod
    def _managed_subtitle_streams(media_item: MediaItem) -> list[dict]:
        extra = load_extra_data(media_item)
        raw_subtitles = extra.get("subtitles") or extra.get("subtitle_tracks") or []
        if not isinstance(raw_subtitles, list):
            return []

        streams = []
        for index, raw in enumerate(raw_subtitles):
            if not isinstance(raw, dict):
                continue
            language = raw.get("language") or raw.get("lang")
            if not isinstance(language, str) or not language.strip():
                continue
            subtitle_id = str(raw.get("id") or raw.get("guid") or f"managed-{index}")
            path = raw.get("path") if isinstance(raw.get("path"), str) else None
            url = raw.get("url") if isinstance(raw.get("url"), str) else None
            is_uploaded = bool(path and path.startswith("uploaded:"))
            streams.append(
                {
                    "id": subtitle_id,
                    "index": None,
                    "language": language.strip(),
                    "title": raw.get("title")
                    if isinstance(raw.get("title"), str)
                    else None,
                    "codec_name": raw.get("format")
                    if isinstance(raw.get("format"), str)
                    else None,
                    "format": raw.get("format")
                    if isinstance(raw.get("format"), str)
                    else None,
                    "forced": bool(raw.get("is_forced") or raw.get("forced")),
                    "default": bool(raw.get("is_default") or raw.get("default")),
                    "stream_index": None,
                    "source": "uploaded" if is_uploaded else "managed",
                    "url": url,
                    "content_url": (
                        f"/api/media/{media_item.guid}/subtitles/"
                        f"{quote(subtitle_id, safe='')}/content"
                        if (is_uploaded or url)
                        else None
                    ),
                }
            )
        return streams
