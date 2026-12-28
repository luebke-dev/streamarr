"""Transcoding defaults used at admission time and by the settings API."""

from typing import Any

from streamarr.modules.playback.services import trickplay
from streamarr.modules.settings.models.setting import DEFAULT_SETTINGS
from streamarr.modules.settings.schemas.settings import TranscodingSettingsUpdate
from streamarr.modules.settings.services.store import SettingsService


async def read_transcoding_settings(store: SettingsService) -> dict[str, Any]:
    """Read all exposed fields in one cache-aware query."""
    defaults = {
        "ffmpeg_image": None,
        "allowed_video_codecs": ["h264", "h265", "av1", "vp9"],
        "allowed_audio_codecs": ["aac", "opus", "mp3"],
        "default_audio_bitrate": "128k",
        "default_crf": 23,
        "hls_segment_duration": 6,
        "thread_count": 0,
        "max_concurrent_transcodes": 0,
        "prefer_compatible_codecs": False,
        "trickplay_cache_max_gb": trickplay.DEFAULT_MAX_CACHE_GB,
    }
    keys = {
        f"transcoding.{name}": name for name in TranscodingSettingsUpdate.model_fields
    }
    missing = object()
    values = await store.get_many(list(keys), default=missing)
    return {
        name: DEFAULT_SETTINGS.get(key, defaults.get(name))
        if values[key] is missing
        else values[key]
        for key, name in keys.items()
    }
