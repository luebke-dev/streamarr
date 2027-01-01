"""Playback source decision helpers shared by playback endpoints."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import UUID

from streamarr.modules.media.models.media import MediaFile, MediaItem, MediaType
from streamarr.modules.transcoding.bitrate import (
    exceeds_stream_bitrate,
    video_ceiling_kbps,
)
from streamarr.modules.transcoding.formats import (
    RESOLUTION_HEIGHTS,
    TranscodingDisallowedError,
    capped_resolution,
    display_quality,
    exceeds_resolution,
    ffmpeg_size,
    resolution_name,
    validate_codecs,
    video_hdr_info,
)
from streamarr.modules.transcoding.formats import (
    video_name as _video_name,
)

logger = logging.getLogger(__name__)


# ===========================================================================
# Canonical codec/container decision logic.
#
# This is the single source of truth for codec negotiation and quality
# restriction decisions. ``streamarr.modules.playback.services.play`` re-exports these names for
# backwards compatibility.
# ===========================================================================

# ---------------------------------------------------------------------------
# Quality / resolution constants (used by apply_quality_restrictions and others)
# ---------------------------------------------------------------------------

QUALITY_TO_RESOLUTION: dict[str, str] = {
    "sd": "480p",
    "hd": "720p",
    "fhd": "1080p",
    "uhd": "4k",
}

RESOLUTION_ORDER = {label: rank for rank, label in enumerate(RESOLUTION_HEIGHTS, 1)}

# Audio codecs that retain the original samples bit-for-bit. ``copy`` of any
# of these counts as lossless playback. Anything else (aac/opus/mp3/vorbis/
# ac3/eac3/...) is lossy.
LOSSLESS_AUDIO_CODECS: set[str] = {
    "flac", "alac", "ape", "wav", "wavpack", "dsd", "dsf", "tta",
    "pcm", "pcm_s16le", "pcm_s24le", "pcm_f32le",
}

# Hard cap on audio bitrate when the user is restricted to lossy quality.
# 320 kbps AAC is the established "transparent lossy" reference point.
LOSSY_AUDIO_BITRATE_CAP = "320k"

# Fallback lossy codec when forcing a re-encode away from a lossless source.
LOSSY_FALLBACK_CODEC = "aac"


# ---------------------------------------------------------------------------
# Data classes for structured returns
# ---------------------------------------------------------------------------

@dataclass
class CodecNegotiationResult:
    """Result of codec negotiation between client capabilities and source file."""
    video_codec: str | None
    audio_codec: str
    resolution: str | None
    transcode_reasons: list[str] = field(default_factory=list)


@dataclass
class QualityRestrictionResult:
    """Result of applying quality restrictions based on user permissions."""
    client_max_resolution: str | None
    video_permitted: bool
    denial_reason: str | None = None


@dataclass
class AudioQualityRestrictionResult:
    """Result of applying audio-quality permission restrictions."""
    audio_codec: str | None
    audio_bitrate: str | None
    audio_permitted: bool
    denial_reason: str | None = None
    requires_lossy_encode: bool = False


# ---------------------------------------------------------------------------
# Quality restrictions (permission-based quality capping)
# ---------------------------------------------------------------------------

def apply_quality_restrictions(
    max_video_quality: str | None,
    client_max_resolution: str | None,
    transcoding_max_resolution: str | None = None,
) -> QualityRestrictionResult:
    """Apply permission-based quality restrictions to determine effective max resolution.

    Caps resolution based on the user's max_video_quality permission and the
    server-wide ``transcoding.max_resolution`` system setting, choosing the
    most restrictive of all three constraints.

    Args:
        max_video_quality: User's max video quality permission (e.g. "sd", "hd", "fhd", "uhd").
                           None means no video access permitted.
        client_max_resolution: Client-requested max resolution (e.g. "480p", "720p", "1080p", "4k").
        transcoding_max_resolution: Server-wide hard cap from system settings
            (same labels as client_max_resolution). Optional.

    Returns:
        QualityRestrictionResult with the effective client_max_resolution and whether video is permitted.
    """
    if not max_video_quality:
        return QualityRestrictionResult(
            client_max_resolution=client_max_resolution,
            video_permitted=False,
            denial_reason="Video playback not permitted",
        )

    permission_max_res = QUALITY_TO_RESOLUTION.get(max_video_quality)
    if not permission_max_res:
        permission_max_res = None

    # Pick the strictest constraint (lowest rank wins).
    candidates: list[str] = []
    if permission_max_res:
        candidates.append(permission_max_res)
    for label in (transcoding_max_resolution, client_max_resolution):
        if label and resolution_name(label) in RESOLUTION_ORDER:
            candidates.append(resolution_name(label))

    if not candidates:
        return QualityRestrictionResult(
            client_max_resolution=client_max_resolution,
            video_permitted=True,
        )

    effective = min(candidates, key=RESOLUTION_ORDER.__getitem__)

    return QualityRestrictionResult(
        client_max_resolution=effective,
        video_permitted=True,
    )


def _bitrate_to_kbps(bitrate: str | None) -> int | None:
    """Parse '320k' / '256000' style bitrate strings to integer kbps."""
    if not bitrate:
        return None
    s = str(bitrate).strip().lower()
    try:
        if s.endswith("k"):
            return int(float(s[:-1]))
        if s.endswith("m"):
            return int(float(s[:-1]) * 1000)
        # plain bps
        return max(1, int(float(s)) // 1000)
    except (ValueError, TypeError, OverflowError):
        return None


def apply_audio_quality_restrictions(
    *,
    max_audio_quality: str | None,
    requested_audio_codec: str | None,
    source_audio_codec: str | None,
    requested_audio_bitrate: str | None,
) -> AudioQualityRestrictionResult:
    """Cap audio codec/bitrate per the user's ``max_audio_quality`` permission.

    Rules:
    - ``None``: audio playback denied (deliberately blank permission).
    - ``"lossless"``: no caps — caller's choices pass through.
    - ``"lossy"``: bitrate capped at 320 kbps and ``copy`` of a lossless
      source is rewritten to the AAC fallback so the original lossless
      stream never leaves the server.
    """
    if not max_audio_quality:
        return AudioQualityRestrictionResult(
            audio_codec=requested_audio_codec,
            audio_bitrate=requested_audio_bitrate,
            audio_permitted=False,
            denial_reason="Audio playback not permitted",
        )

    if max_audio_quality == "lossless":
        return AudioQualityRestrictionResult(
            audio_codec=requested_audio_codec,
            audio_bitrate=requested_audio_bitrate,
            audio_permitted=True,
        )

    # lossy: clamp bitrate, refuse copy of lossless source.
    capped_bitrate = requested_audio_bitrate
    cap_kbps = _bitrate_to_kbps(LOSSY_AUDIO_BITRATE_CAP)
    req_kbps = _bitrate_to_kbps(requested_audio_bitrate)
    if cap_kbps and (req_kbps is None or req_kbps > cap_kbps):
        capped_bitrate = LOSSY_AUDIO_BITRATE_CAP

    capped_codec = requested_audio_codec
    src = (source_audio_codec or "").lower()
    if src in LOSSLESS_AUDIO_CODECS and (requested_audio_codec or "copy").lower() in LOSSLESS_AUDIO_CODECS | {"copy"}:
        capped_codec = LOSSY_FALLBACK_CODEC

    return AudioQualityRestrictionResult(
        audio_codec=capped_codec,
        audio_bitrate=capped_bitrate,
        audio_permitted=True,
        requires_lossy_encode=src in LOSSLESS_AUDIO_CODECS,
    )


# ---------------------------------------------------------------------------
# Codec negotiation
# ---------------------------------------------------------------------------

def _video_codec_names(codecs: str) -> list[str]:
    return [_video_name(name) for name in codecs.split(",")]


def capped_video_bitrate(limit_bps: int | None, video: str | None, audio: str | None) -> str | None:
    """Reserve audio and 10% overhead within the total client bandwidth."""
    if not limit_bps:
        return video
    available = limit_bps * 9 // 10000 - (_bitrate_to_kbps(audio) or 128)
    if available < 1:
        raise PlaybackDecisionError(422, "Client bitrate is too low for video and audio")
    configured = _bitrate_to_kbps(video)
    return f"{min(configured or available, available)}k"


def video_bitrate_for_output(
    *,
    codec: str | None,
    resolution: str | None,
    file: MediaFile,
    probe: dict | None,
    server_limit: str | None,
    request_limit: str | None,
    client_limit: int | None,
    audio_bitrate: str | None,
) -> str | None:
    """Apply one encoder budget to starts, seeks and track changes after negotiation."""
    if not codec or codec == "copy":
        return None
    video, _ = _primary_streams(probe or {})
    ceiling = video_ceiling_kbps(
        codec, resolution, video.get("width") or file.width, video.get("height") or file.height,
        video.get("frame_rate") or video.get("avg_frame_rate") or video.get("r_frame_rate"),
    )
    for rate in (server_limit, request_limit):
        if rate:
            kbps = _bitrate_to_kbps(rate)
            if not kbps or kbps < 1:
                raise PlaybackDecisionError(422, "Invalid video bitrate")
            ceiling = min(ceiling, kbps)
    return capped_video_bitrate(client_limit, f"{ceiling}k", audio_bitrate)


def is_direct_playable(
    source_info: dict,
    supported_video_codecs: str | None,
    supported_audio_codecs: str | None,
) -> bool:
    """Return True iff the source can be served without re-encoding.

    Used to decide whether playback may proceed when ``transcoding.enabled``
    is false on the server.
    """
    audio = (source_info.get("audio_codec") or "").lower()
    if audio not in _audio_codec_names(supported_audio_codecs):
        return False
    video = source_info.get("video_codec")
    return not video or _video_name(video) in _video_codec_names(supported_video_codecs or "")


def _audio_codec_names(codecs: str | None) -> set[str]:
    return {name.lower() for name in capability_values(codecs)}


def _negotiate_audio(source_info, supported_audio_codecs, requested_audio_codec):
    codec = (source_info.get("audio_codec") or "").lower()
    supported = _audio_codec_names(supported_audio_codecs)
    if codec in supported:
        if source_info.get("video_codec"):
            return "copy"
        if codec in {"aac", "mp3", "opus", "flac"}:
            return codec
    return "aac" if "aac" in supported else requested_audio_codec


_VIDEO_PRIORITY = ("h265", "h264", "vp9", "av1")


def _negotiate_video(source, supported, limit, width, height, requested, resolution):
    resolution = capped_resolution(resolution, limit, width=width, height=height)
    if resolution and requested == "copy":
        requested = "h264"
    if supported:
        codecs = _video_codec_names(supported)
        codec = _video_name(source)
        if codec in _VIDEO_PRIORITY and codec in codecs:
            return (codec if resolution else "copy"), resolution
        requested = next((name for name in _VIDEO_PRIORITY if name in codecs), "h264")

    if (
        limit in RESOLUTION_HEIGHTS
        and limit != "4k"
        and not resolution
        and requested != "copy"
    ):
        if not height or height >= RESOLUTION_HEIGHTS[limit]:
            resolution = ffmpeg_size(limit)
    return requested, resolution


def negotiate_codecs(
    source_info: dict,
    probe_data: dict | None,
    file,
    supported_video_codecs: str | None,
    supported_audio_codecs: str | None,
    client_max_resolution: str | None,
    requested_video_codec: str = "h264",
    requested_audio_codec: str = "aac",
    requested_resolution: str | None = None,
    transcoding_settings: dict | None = None,
) -> CodecNegotiationResult:
    """Negotiate effective codecs based on client capabilities and source file.

    Args:
        source_info: Dict from extract_source_info() with video_codec, audio_codec, etc.
        probe_data: Parsed probe data dict (may be None)
        file: MediaFile object
        supported_video_codecs: Comma-separated client video codecs (e.g. "h264,h265")
        supported_audio_codecs: Comma-separated client audio codecs (e.g. "aac,opus")
        client_max_resolution: Client max resolution ("4k", "1080p", "720p", "480p")
        requested_video_codec: Default video codec from query param
        requested_audio_codec: Default audio codec from query param
        requested_resolution: Explicitly requested resolution

    Returns:
        CodecNegotiationResult with effective codecs and resolution
    """
    validate_codecs(
        transcoding_settings or {}, requested_video_codec, requested_audio_codec
    )
    source = source_info.get("video_codec")
    effective_audio_codec = requested_audio_codec
    if probe_data and supported_audio_codecs:
        effective_audio_codec = _negotiate_audio(source_info, supported_audio_codecs, requested_audio_codec)

    if not source:
        return CodecNegotiationResult(
            video_codec=None, audio_codec=effective_audio_codec, resolution=None,
        )

    effective_video_codec, effective_resolution = _negotiate_video(
        source, supported_video_codecs, client_max_resolution,
        source_info.get("width") or getattr(file, "width", None),
        source_info.get("height") or getattr(file, "height", None),
        requested_video_codec, requested_resolution,
    )

    needs_mapping = source_info.get("requires_dovi_mapping")
    if needs_mapping and effective_video_codec == "copy":
        # The Coordinator must decode the base layer and apply the RPU before encoding.
        supported = _video_codec_names(supported_video_codecs or "")
        effective_video_codec = "h265" if "h265" in supported and "h264" not in supported else "h264"
    if effective_resolution or needs_mapping:
        validate_codecs(transcoding_settings or {}, effective_video_codec, None)

    logger.info(
        "Final codec selection: video=%s, audio=%s, resolution=%s",
        effective_video_codec, effective_audio_codec, effective_resolution,
    )

    return CodecNegotiationResult(
        video_codec=effective_video_codec,
        audio_codec=effective_audio_codec,
        resolution=effective_resolution,
    )


def audio_streams(probe: dict | None) -> list[dict]:
    """Return tracks in audio-relative order, including raw ffprobe responses."""
    if not probe:
        return []
    streams = probe.get("audio_streams")
    if streams is not None:
        return streams
    return [
        stream for stream in probe.get("streams") or []
        if isinstance(stream, dict) and stream.get("codec_type") == "audio"
    ]


def default_audio_index(tracks: list[dict]) -> int:
    return next((
        i for i, track in enumerate(tracks)
        if track.get("default") or (track.get("disposition") or {}).get("default")
    ), 0)


def _primary_streams(probe_data: dict) -> tuple[dict, dict]:
    videos = probe_data.get("video_streams")
    audios = probe_data.get("audio_streams")
    if videos or audios:
        return (videos[0] if videos else {}, audios[0] if audios else {})

    streams = probe_data.get("streams") or []

    def first(kind: str) -> dict:
        return next((s for s in streams if s.get("codec_type") == kind and s.get("codec_name")), {})

    return first("video"), first("audio")


def extract_source_info(probe_data: dict | None, file=None) -> dict:
    """Extract source codec info from probe data.

    Primarily expects the canonical structured format with
    ``video_streams`` / ``audio_streams`` arrays (as produced by
    :func:`streamarr.modules.libraries.types.base.structure_probe_data`).

    For backwards compatibility with data written before the format was
    unified, it also handles:
    - Raw ffprobe JSON with a ``streams`` array
    - Legacy flat dicts with ``video_codec``, ``audio_codec``, etc.

    Args:
        probe_data: Parsed probe data dict
        file: Optional MediaFile for fallback values (codec, width, height)

    Returns:
        Dict with keys: video_codec, audio_codec, bit_depth, width, height
    """
    info = {
        "video_codec": None,
        "audio_codec": None,
        "bit_depth": 8,
        "width": file.width if file else 0,
        "height": file.height if file else 0,
    }

    if not probe_data:
        if file:
            info["video_codec"] = file.codec
        return info

    video, audio = _primary_streams(probe_data)
    if video or audio or probe_data.get("streams"):
        info["video_codec"] = video.get("codec_name")
        info["audio_codec"] = audio.get("codec_name")
        pix_fmt = video.get("pix_fmt") or ""
        if "10" in pix_fmt:
            info["bit_depth"] = 10
        elif "12" in pix_fmt:
            info["bit_depth"] = 12
    else:
        # Legacy flat probe data.
        video = probe_data
        info["video_codec"] = video.get("video_codec")
        if codec := video.get("audio_codec"):
            info["audio_codec"] = codec.lower()
        if video.get("hdr_format"):
            info["bit_depth"] = 10

    info["requires_dovi_mapping"] = video_hdr_info(probe_data)[1] == 5

    for dimension in ("width", "height"):
        info[dimension] = video.get(dimension) or info[dimension]

    # Fallback to file.codec for video — only if the file has video dimensions
    if not info["video_codec"] and file and file.width and file.height:
        info["video_codec"] = file.codec

    return info


def _video_reasons(source: dict, codec: str | None, resolution: str | None, supported: str | None) -> list[str]:
    if codec in (None, "copy"):
        return []
    reasons = []
    if source.get("requires_dovi_mapping"):
        reasons.append("Dolby Vision profile 5 → SDR")
    original = source["video_codec"]
    if original and supported and _video_name(original) not in _video_codec_names(supported):
        reasons.append(f"Client does not support {original}")
    if source["bit_depth"] > 8:
        reasons.append(f"{source['bit_depth']}-bit → 8-bit conversion")
    if resolution:
        reasons.append(f"Resolution: {resolution}")
    return reasons or [f"Video: {original or 'unknown'} → {codec}"]


def build_stream_info(
    file,
    probe_data: dict | None,
    effective_video_codec: str | None,
    effective_audio_codec: str,
    effective_resolution: str | None,
    video_codec: str,
    audio_codec: str,
    supported_video_codecs: str | None,
    supported_audio_codecs: str | None,
    client_max_resolution: str | None,
    *,
    max_height: int | None = None,
    max_bitrate: int | None = None,
    max_video_bitrate: str | None = None,
    source_info: dict | None = None,
) -> dict:
    """Report the selected source, actual output and allowed quality ceiling.

    Args:
        file: MediaFile object
        probe_data: Parsed probe data dict
        effective_video_codec: The codec actually used for transcoding
        effective_audio_codec: The audio codec actually used
        effective_resolution: The resolution actually used
        video_codec: Originally requested video codec
        audio_codec: Originally requested audio codec
        supported_video_codecs: Client's supported video codecs (comma-separated)
        supported_audio_codecs: Client's supported audio codecs (comma-separated)
        client_max_resolution: Client's max resolution capability
        max_height: Highest output tier allowed by device, server and account.
        max_bitrate: Combined client budget in bit/s.
        max_video_bitrate: Dispatched encoder ceiling, not a measured average.
        source_info: Previously parsed source data, if available

    Returns:
        Dict with source_file, transcoding, transcoding_reasons, client_capabilities
    """
    src = extract_source_info(probe_data, file) if source_info is None else source_info
    transcoding_reasons = _video_reasons(
        src, effective_video_codec, effective_resolution, supported_video_codecs
    )
    if effective_audio_codec != "copy":
        audio = src["audio_codec"]
        label = f"Audio: {audio}" if audio else "Audio transcoding"
        transcoding_reasons.append(f"{label} → {effective_audio_codec}")

    # The runner is chosen at dispatch. Never infer its hardware from the API host.
    hw_accel = None
    video_kbps = _bitrate_to_kbps(max_video_bitrate)
    return {
        "source_file": {
            "file_guid": str(file.guid) if getattr(file, "guid", None) else None,
            "file_name": Path(file.file_path).name if file.file_path else "Unknown",
            "file_size": file.file_size,
            "duration": file.duration,
            "video_codec": src["video_codec"] or "unknown",
            "audio_codec": src["audio_codec"] or "unknown",
            "width": src["width"] or 0,
            "height": src["height"] or 0,
            "bit_depth": src["bit_depth"],
        },
        "transcoding": {
            "video_codec": effective_video_codec,
            "audio_codec": effective_audio_codec,
            "resolution": effective_resolution,
            "max_height": max_height,
            "max_video_bitrate": video_kbps * 1000 if video_kbps else None,
            "hw_accel": hw_accel,
            "requested_video_codec": video_codec,
            "requested_audio_codec": audio_codec,
        },
        "transcoding_reasons": transcoding_reasons,
        "client_capabilities": {
            "supported_video_codecs": supported_video_codecs,
            "supported_audio_codecs": supported_audio_codecs,
            "max_resolution": client_max_resolution,
            "max_bitrate": max_bitrate,
        },
    }


class PlaybackDecisionError(Exception):
    """Raised when playback decision rules reject a source."""

    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


@dataclass
class PlaybackClientContext:
    capabilities: dict
    supported_video_codecs: str | None
    supported_audio_codecs: str | None
    supported_containers: str | None
    client_max_resolution: str | None
    max_bitrate: int | None
    supports_direct_play: bool
    supports_direct_stream: bool
    supports_transcoding: bool

    def response_payload(self, profile_id: str | None) -> dict[str, Any]:
        return {
            "profile_id": profile_id,
            "supported_video_codecs": self.supported_video_codecs,
            "supported_audio_codecs": self.supported_audio_codecs,
            "supported_containers": capability_values(
                self.capabilities.get("supported_containers")
            ),
            "max_resolution": self.client_max_resolution,
            "max_bitrate": self.max_bitrate,
            "supports_direct_play": self.supports_direct_play,
            "supports_direct_stream": self.supports_direct_stream,
            "supports_transcoding": self.supports_transcoding,
        }


@dataclass
class PlaybackSourceDecision:
    file: MediaFile
    probe_data: dict | None
    source_info: dict
    audio_only: bool
    codec_result: CodecNegotiationResult | None
    stream_info: dict | None
    needs_transcode: bool
    client_bitrate_exceeded: bool
    can_direct_file_play: bool
    can_direct_play: bool
    can_direct_stream: bool
    can_transcode: bool
    playback_method: str
    direct_reasons: list[str]
    direct_stream_reasons: list[str]
    transcode_reasons: list[str]
    effective_video_codec: str | None
    effective_audio_codec: str | None
    effective_audio_bitrate: str | None
    effective_resolution: str | None
    copy_allowed: bool = False
    max_height: int | None = None

    def media_source_payload(
        self,
        *,
        media_id: UUID,
        profile_id: str | None,
        device_guid: UUID | None,
        supported_containers: str | None,
        max_bitrate: int | None,
    ) -> dict[str, Any]:
        file_name = self.file.file_name
        if not file_name and self.file.file_path:
            file_name = Path(self.file.file_path).name

        return {
            "id": str(self.file.guid),
            "file_guid": str(self.file.guid),
            "file_name": file_name,
            "container": source_container(self.file),
            "path": self.file.file_path,
            "size": self.file.file_size,
            "duration": self.file.duration,
            "width": self.file.width or self.source_info.get("width"),
            "height": self.file.height or self.source_info.get("height"),
            "bitrate": self.file.bitrate,
            "quality": display_quality(self.file.quality, self.file.height, self.file.width),
            "audio_only": self.audio_only,
            "source_info": self.source_info,
            "playback_method": self.playback_method,
            "can_direct_play": self.can_direct_play,
            "can_direct_stream": self.can_direct_stream,
            "can_transcode": self.can_transcode,
            "direct_play_url": (
                f"/api/media/{media_id}/files/{self.file.guid}/download"
                if self.can_direct_play
                else None
            ),
            "direct_stream_url": (
                play_url(
                    media_id,
                    self.file.guid,
                    profile_id=profile_id,
                    device_guid=str(device_guid) if device_guid else None,
                    supported_containers=supported_containers,
                    client_max_bitrate=str(max_bitrate) if max_bitrate else None,
                    video_codec="copy",
                    audio_codec="copy",
                )
                if self.can_direct_stream
                else None
            ),
            "transcode_url": (
                play_url(
                    media_id,
                    self.file.guid,
                    profile_id=profile_id,
                    device_guid=str(device_guid) if device_guid else None,
                    supported_containers=supported_containers,
                    client_max_bitrate=str(max_bitrate) if max_bitrate else None,
                )
                if self.can_transcode
                else None
            ),
            "direct_play_reasons": self.direct_reasons,
            "direct_stream_reasons": self.direct_stream_reasons,
            "transcode_reasons": self.transcode_reasons,
            "stream_info": self.stream_info,
        }


def parse_probe_data(raw_probe_data: str | dict | None) -> dict | None:
    if not raw_probe_data:
        return None
    if isinstance(raw_probe_data, dict):
        return raw_probe_data
    try:
        parsed = json.loads(raw_probe_data)
        return parsed if isinstance(parsed, dict) else None
    except (TypeError, json.JSONDecodeError):
        return None


def csv_or_capability(
    explicit: str | None,
    capabilities: dict,
    key: str,
) -> str | None:
    if explicit:
        return explicit
    raw = capabilities.get(key)
    if isinstance(raw, str):
        return raw
    if isinstance(raw, list):
        values = [str(value).strip() for value in raw if str(value).strip()]
        return ",".join(values) if values else None
    return None


def int_or_capability(
    explicit: int | None,
    capabilities: dict,
    key: str,
) -> int | None:
    if explicit is not None:
        return explicit
    raw = capabilities.get(key)
    if raw is None or raw == "":
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def capability_values(raw: str | list | tuple | None) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, str):
        values = raw.split(",")
    else:
        values = list(raw)
    return [str(value).strip() for value in values if str(value).strip()]


def source_container(media_file: MediaFile) -> str | None:
    container = (media_file.format or "").strip().lower()
    if container:
        return container.lstrip(".")
    if media_file.file_name and "." in media_file.file_name:
        return media_file.file_name.rsplit(".", 1)[-1].lower()
    if media_file.file_path and "." in media_file.file_path:
        return media_file.file_path.rsplit(".", 1)[-1].lower()
    return None


def supports_container(media_file: MediaFile, capabilities: dict) -> bool:
    containers = capabilities.get("supported_containers")
    if not containers:
        return True
    source = source_container(media_file)
    if not source:
        return False
    container_values = containers.split(",") if isinstance(containers, str) else containers
    return source in {
        str(container).strip().lower().lstrip(".")
        for container in container_values
        if str(container).strip()
    }


def browser_direct_play_container(media_file: MediaFile) -> bool:
    return (source_container(media_file) or "").lower() in {
        "mp4",
        "m4v",
        "mov",
        "webm",
        "ogg",
        "ogv",
    }


def direct_file_play_container(media_file: MediaFile, capabilities: dict) -> bool:
    if capabilities.get("supported_containers"):
        return supports_container(media_file, capabilities)
    return browser_direct_play_container(media_file)


def play_url(media_id: UUID, media_source_id: UUID, **params: str | None) -> str:
    query_params = {
        "media_source_id": str(media_source_id),
        **{key: value for key, value in params.items() if value is not None},
    }
    query = "&".join(f"{key}={value}" for key, value in query_params.items())
    return f"/api/play/{media_id}?{query}"


def needs_transcode(codec_result: CodecNegotiationResult | None) -> bool:
    if codec_result is None:
        return True
    return (
        codec_result.video_codec not in (None, "copy")
        or codec_result.audio_codec not in (None, "copy")
        or codec_result.resolution is not None
    )


def direct_file_eligible(context: PlaybackClientContext, media_file: MediaFile, bitrate_exceeded: bool, start_position: float | None) -> bool:
    return (
        context.supports_direct_play
        and not bitrate_exceeded
        and start_position in (None, 0)
        and direct_file_play_container(media_file, context.capabilities)
    )


def _playback_source(
    media_file: MediaFile,
    probe: dict | None,
    audio_index: int | None,
    direct_audio_tracks: bool,
) -> tuple[dict | None, dict]:
    """Plan codecs and direct play against the track the viewer will hear."""
    if probe is None:
        probe = parse_probe_data(media_file.probe_data)
    info = extract_source_info(probe, media_file)
    tracks = audio_streams(probe)
    if audio_index is not None and 0 <= audio_index < len(tracks):
        if codec := tracks[audio_index].get("codec_name"):
            info["audio_codec"] = codec
        # A browser might play either the first or the flagged default track.
        # Both must agree with the selection, otherwise remux just this audio.
        if not direct_audio_tracks and (audio_index != 0 or default_audio_index(tracks) != 0):
            info["requires_audio_mapping"] = True
    return probe, info


def _direct_play_constraints(context, source_info, media_file, requires_lossy_encode):
    direct_reasons: list[str] = []
    direct_stream_reasons: list[str] = []
    codec_compatible = is_direct_playable(
        source_info,
        context.supported_video_codecs,
        context.supported_audio_codecs,
    )
    if source_info.get("requires_audio_mapping"):
        direct_reasons.append("client needs server-side audio selection")
    if source_info.get("requires_dovi_mapping"):
        direct_reasons.append("Dolby Vision profile 5 requires tone mapping")
        direct_stream_reasons.append("Dolby Vision profile 5 requires tone mapping")
    if not codec_compatible:
        direct_reasons.append("client codec support does not match source")
        direct_stream_reasons.append("client codec support does not match source")
    if requires_lossy_encode:
        direct_reasons.append("audio quality policy requires lossy encoding")
        direct_stream_reasons.append("audio quality policy requires lossy encoding")
    if not supports_container(media_file, context.capabilities):
        direct_reasons.append("client container support does not match source")

    client_bitrate_exceeded = exceeds_stream_bitrate(media_file.bitrate, context.max_bitrate)
    if client_bitrate_exceeded:
        direct_reasons.append("source bitrate exceeds client maximum")
        direct_stream_reasons.append("source bitrate exceeds client maximum")

    can_direct_play = context.supports_direct_play and not direct_reasons
    if not context.supports_direct_play:
        direct_reasons.append("device does not support direct play")

    return direct_reasons, direct_stream_reasons, codec_compatible, client_bitrate_exceeded, can_direct_play


def _apply_bitrate_limit(
    codec_result, source_info, context, transcoding_settings, raise_on_transcoding_disallowed,
    effective_audio_codec, requested_resolution, transcode_reasons,
):
    if source_info.get("video_codec"):
        if not transcoding_settings.get("enabled") and raise_on_transcoding_disallowed:
            raise PlaybackDecisionError(422, "Source exceeds client bitrate and transcoding is disabled")
        if codec_result.video_codec == "copy":
            codec_result.video_codec = _video_name(source_info["video_codec"])
        transcode_reasons.append("source bitrate exceeds client maximum")
    elif not needs_transcode(codec_result):
        if not context.supports_transcoding:
            raise PlaybackDecisionError(
                422, "Source bitrate exceeds the client maximum and this device does not support transcoding."
            )
        codec_result.video_codec = None
        codec_result.audio_codec = effective_audio_codec
        codec_result.resolution = requested_resolution


def _record_unavailable_methods(
    context: PlaybackClientContext, enabled: bool, can_direct_play: bool,
    direct_stream_reasons: list[str], transcode_reasons: list[str],
) -> None:
    if not context.supports_direct_stream:
        direct_stream_reasons.append("device does not support direct stream")
    if can_direct_play:
        direct_stream_reasons.append("direct play is available")
    if not context.supports_transcoding:
        transcode_reasons.append("device does not support transcoding")
    if not enabled:
        direct_stream_reasons.append("server transcoding is disabled")
        transcode_reasons.append("server transcoding is disabled")


def _enforce_transcode_policy(context, enabled, codecs, source, copy_allowed) -> bool:
    """Return whether encoding is still required after applying server policy."""
    if not context.supports_transcoding:
        raise PlaybackDecisionError(422, "This device does not support transcoding.")
    if enabled:
        return True
    if not copy_allowed:
        raise PlaybackDecisionError(
            422,
            "This file requires transcoding which is disabled by the "
            "administrator. Try a client that supports the source codecs.",
        )
    codecs.video_codec = "copy" if source.get("video_codec") else None
    codecs.audio_codec = "copy"
    codecs.resolution = None
    return False


class PlaybackDecisionService:
    """Build direct-play/direct-stream/transcode decisions for media files."""

    @staticmethod
    def client_context(
        *,
        capabilities: dict,
        supported_video_codecs: str | None,
        supported_audio_codecs: str | None,
        supported_containers: str | None,
        client_max_resolution: str | None,
        client_max_bitrate: int | None,
    ) -> PlaybackClientContext:
        supported_video_codecs = csv_or_capability(
            supported_video_codecs, capabilities, "supported_video_codecs"
        )
        supported_audio_codecs = csv_or_capability(
            supported_audio_codecs, capabilities, "supported_audio_codecs"
        )
        supported_containers = csv_or_capability(
            supported_containers, capabilities, "supported_containers"
        )
        if supported_containers:
            capabilities = {**capabilities, "supported_containers": supported_containers}
        client_max_resolution = (
            client_max_resolution or capabilities.get("max_resolution") or None
        )
        max_bitrate = int_or_capability(
            client_max_bitrate, capabilities, "max_bitrate"
        )

        return PlaybackClientContext(
            capabilities=capabilities,
            supported_video_codecs=supported_video_codecs,
            supported_audio_codecs=supported_audio_codecs,
            supported_containers=supported_containers,
            client_max_resolution=client_max_resolution,
            max_bitrate=max_bitrate,
            supports_direct_play=capabilities.get("supports_direct_play", True) is not False,
            supports_direct_stream=capabilities.get("supports_direct_stream", True) is not False,
            supports_transcoding=capabilities.get("supports_transcoding", True) is not False,
        )

    def decide_source(
        self,
        *,
        media_item: MediaItem,
        media_file: MediaFile,
        permissions,
        context: PlaybackClientContext,
        transcoding_settings: dict,
        requested_video_codec: str,
        requested_audio_codec: str,
        requested_audio_bitrate: str | None,
        requested_resolution: str | None,
        start_position: float | None = None,
        raise_on_transcoding_disallowed: bool = False,
        audio_stream_index: int | None = None,
        direct_audio_tracks: bool = True,
        probe_data: dict | None = None,
    ) -> PlaybackSourceDecision:
        probe_data, source_info = _playback_source(
            media_file, probe_data, audio_stream_index, direct_audio_tracks,
        )
        audio_only = media_item.media_type == MediaType.SONGS or not source_info.get(
            "video_codec"
        )

        quality_result = apply_quality_restrictions(
            max_video_quality=permissions.max_video_quality,
            client_max_resolution=context.client_max_resolution,
            transcoding_max_resolution=transcoding_settings.get("max_resolution"),
        )
        if not quality_result.video_permitted and source_info.get("video_codec"):
            raise PlaybackDecisionError(403, quality_result.denial_reason or "Video playback restricted")

        audio_quality_result = apply_audio_quality_restrictions(
            max_audio_quality=permissions.max_audio_quality,
            requested_audio_codec=requested_audio_codec,
            source_audio_codec=source_info.get("audio_codec"),
            requested_audio_bitrate=requested_audio_bitrate,
        )
        if not audio_quality_result.audio_permitted:
            raise PlaybackDecisionError(403, audio_quality_result.denial_reason or "Audio playback restricted")

        effective_audio_codec = audio_quality_result.audio_codec or requested_audio_codec
        effective_audio_bitrate = audio_quality_result.audio_bitrate
        effective_client_max_resolution = quality_result.client_max_resolution

        source_height = source_info.get("height") or media_file.height
        limit = RESOLUTION_HEIGHTS.get(effective_client_max_resolution) if effective_client_max_resolution else None
        above_limit = exceeds_resolution(
            source_info.get("width") or media_file.width, source_height, effective_client_max_resolution
        )
        (
            direct_reasons, direct_stream_reasons, codec_compatible, client_bitrate_exceeded, can_direct_play
        ) = _direct_play_constraints(context, source_info, media_file, audio_quality_result.requires_lossy_encode)

        copy_allowed = (
            codec_compatible and not source_info.get("requires_dovi_mapping")
            and not above_limit and not client_bitrate_exceeded
            and not audio_quality_result.requires_lossy_encode
        )
        file_eligible = not source_info.get("requires_audio_mapping") and direct_file_eligible(
            context, media_file, client_bitrate_exceeded, start_position
        )
        codec_result: CodecNegotiationResult | None
        transcode_reasons: list[str]
        stream_info: dict | None
        try:
            codec_result = negotiate_codecs(
                source_info=source_info,
                probe_data=probe_data,
                file=media_file,
                supported_video_codecs=context.supported_video_codecs,
                # Keep the permitted output codec even when the device can decode the original.
                supported_audio_codecs=None if audio_quality_result.requires_lossy_encode else context.supported_audio_codecs,
                client_max_resolution=effective_client_max_resolution,
                requested_video_codec=requested_video_codec,
                requested_audio_codec=effective_audio_codec,
                requested_resolution=requested_resolution,
                transcoding_settings=transcoding_settings,
            )
            transcode_reasons = list(codec_result.transcode_reasons)
        except TranscodingDisallowedError as exc:
            if not raise_on_transcoding_disallowed:
                codec_result = None
                transcode_reasons = [str(exc)]
            elif copy_allowed and file_eligible:
                codec_result = CodecNegotiationResult(
                    video_codec="copy" if source_info.get("video_codec") else None,
                    audio_codec="copy",
                    resolution=None,
                )
                transcode_reasons = []
            else:
                raise PlaybackDecisionError(403, str(exc)) from exc

        should_transcode = needs_transcode(codec_result)
        if client_bitrate_exceeded and codec_result is not None:
            _apply_bitrate_limit(
                codec_result, source_info, context, transcoding_settings, raise_on_transcoding_disallowed,
                effective_audio_codec, requested_resolution, transcode_reasons,
            )
            should_transcode = True

        enabled = bool(transcoding_settings.get("enabled"))
        if raise_on_transcoding_disallowed and should_transcode and codec_result is not None:
            should_transcode = _enforce_transcode_policy(
                context, enabled, codec_result, source_info, copy_allowed,
            )

        if should_transcode and codec_result is not None:
            can_direct_play = False
            direct_reasons.append("stream requires encoding or scaling")
            direct_stream_reasons.append("stream requires encoding or scaling")

        _record_unavailable_methods(
            context, enabled, can_direct_play, direct_stream_reasons, transcode_reasons,
        )
        can_direct_stream = not direct_stream_reasons
        can_transcode = (
            context.supports_transcoding and enabled and codec_result is not None
            and (should_transcode or not can_direct_play)
        )

        can_direct_file_play = not should_transcode and file_eligible and codec_result is not None

        if codec_result is not None:
            stream_info = build_stream_info(
                source_info=source_info,
                file=media_file,
                probe_data=probe_data,
                effective_video_codec=codec_result.video_codec,
                effective_audio_codec=codec_result.audio_codec,
                effective_resolution=codec_result.resolution,
                video_codec=requested_video_codec,
                audio_codec=effective_audio_codec,
                supported_video_codecs=context.supported_video_codecs,
                supported_audio_codecs=context.supported_audio_codecs,
                client_max_resolution=context.client_max_resolution,
                max_height=limit,
                max_bitrate=context.max_bitrate,
            )
        else:
            stream_info = None

        playback_method = (
            "direct_play"
            if can_direct_play
            else "direct_stream"
            if can_direct_stream
            else "transcode"
            if can_transcode
            else "unsupported"
        )

        return PlaybackSourceDecision(
            file=media_file,
            probe_data=probe_data,
            source_info=source_info,
            audio_only=audio_only,
            codec_result=codec_result,
            stream_info=stream_info,
            needs_transcode=should_transcode,
            client_bitrate_exceeded=client_bitrate_exceeded,
            copy_allowed=copy_allowed,
            max_height=limit,
            can_direct_file_play=can_direct_file_play,
            can_direct_play=can_direct_play,
            can_direct_stream=can_direct_stream,
            can_transcode=can_transcode,
            playback_method=playback_method,
            direct_reasons=direct_reasons,
            direct_stream_reasons=direct_stream_reasons,
            transcode_reasons=transcode_reasons,
            effective_video_codec=codec_result.video_codec if codec_result else None,
            effective_audio_codec=effective_audio_codec,
            effective_audio_bitrate=effective_audio_bitrate,
            effective_resolution=codec_result.resolution if codec_result else None,
        )
