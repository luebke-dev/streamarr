"""Output formats shared by playback negotiation and Coordinator scheduling."""

import re

VIDEO_SIZES = {
    "480p": (854, 480),
    "720p": (1280, 720),
    "1080p": (1920, 1080),
    "1440p": (2560, 1440),
    "4k": (3840, 2160),
}
RESOLUTION_HEIGHTS = {label: size[1] for label, size in VIDEO_SIZES.items()}


# The source can be larger than any supported transcode preset.
_DISPLAY_SIZES = ((7680, 4320), *sorted(VIDEO_SIZES.values(), reverse=True))


def nominal_height(height: int | None, width: int | None = None) -> int:
    """Group cropped widescreen sources with their original resolution.

    Only use the width for plausible film frames, at most 3:1. Keep measured
    dimensions for all encoder decisions, device constraints and pixel counts.
    """
    if not height or height < 1:
        return 0
    frame_width = width if width and width <= height * 3 else 0
    for target_width, target_height in _DISPLAY_SIZES:
        if height >= target_height or frame_width >= target_width:
            return target_height
    return height


def resolution_label(height: int | None, width: int | None = None) -> str | None:
    tier = nominal_height(height, width)
    if not tier:
        return None
    if tier < 480:
        return "SD"
    return {4320: "8K", 2160: "4K"}.get(tier, f"{tier}p")


def display_quality(
    quality: str | None, height: int | None, width: int | None
) -> str | None:
    """Correct old height-only labels while preserving named release profiles."""
    if quality and quality != resolution_label(height):
        return quality
    return resolution_label(height, width)


def video_name(codec: str) -> str:
    name = codec.strip().lower()
    return {"hevc": "h265", "avc": "h264"}.get(name, name)


class TranscodingDisallowedError(Exception):
    """A requested or negotiated output codec is forbidden."""


def encoder_allowed(codec: str | None, allowed: list[str] | None) -> bool:
    return not codec or codec == "copy" or not allowed or video_name(codec) in allowed


def validate_codecs(settings: dict, video: str | None, audio: str | None) -> None:
    for kind, requested in (("video", video), ("audio", audio)):
        allowed = settings.get(f"allowed_{kind}_codecs")
        if not encoder_allowed(requested, allowed):
            raise TranscodingDisallowedError(
                f"{kind.title()} codec '{requested}' is not allowed by the "
                f"server. Allowed: {', '.join(allowed)}"
            )


def resolution_name(value: str) -> str:
    # 2160p and 4K describe the same output preset.
    name = value.strip().lower()
    return "4k" if name == "2160p" else name


def output_dimensions(value: str | None) -> tuple[int, int] | None:
    if not value:
        return None
    name = resolution_name(value)
    if name in VIDEO_SIZES:
        return VIDEO_SIZES[name]
    match = re.fullmatch(r"([1-9][0-9]{0,4})x([1-9][0-9]{0,4})", name)
    return (int(match[1]), int(match[2])) if match else None


def ffmpeg_size(value: str | None) -> str | None:
    size = output_dimensions(value)
    return f"{size[0]}x{size[1]}" if size else value


def fits(size: tuple[int, int] | None, limit: str) -> bool:
    """Compare both edges so portrait video fits and ultrawide output cannot slip through."""
    if limit not in VIDEO_SIZES or not size or min(size) <= 0:
        return False
    width, height = VIDEO_SIZES[limit]
    return max(size) <= width and min(size) <= height


def exceeds_resolution(
    width: int | None, height: int | None, limit: str | None
) -> bool:
    """Check the measured frame against the output limit, including cropped widescreen."""
    if not limit or limit not in VIDEO_SIZES:
        return False
    if width and height:
        return not fits((width, height), limit)
    return bool(height and height > RESOLUTION_HEIGHTS[limit])


def capped_resolution(
    requested: str | None,
    limit: str | None,
    *,
    width: int | None = None,
    height: int | None = None,
) -> str | None:
    """Limit explicit sizes and unscaled sources alike on initial playback and seek."""
    if not limit or limit not in VIDEO_SIZES:
        return requested
    if requested:
        return (
            requested
            if fits(output_dimensions(requested), limit)
            else ffmpeg_size(limit)
        )
    return ffmpeg_size(limit) if exceeds_resolution(width, height, limit) else None


def video_hdr_info(probe: dict | None) -> tuple[bool, int | None]:
    """Inspect the primary stream FFmpeg maps, including its Dolby Vision record."""
    if not probe:
        return False, None
    videos = probe.get("video_streams") or [
        stream
        for stream in probe.get("streams") or []
        if isinstance(stream, dict) and stream.get("codec_type") == "video"
    ]
    video = videos[0] if videos else probe
    if not isinstance(video, dict):
        return False, None
    profile = None
    for record in (video, *(video.get("side_data_list") or [])):
        if not isinstance(record, dict):
            continue
        value = str(record.get("dv_profile"))
        if (
            value.isascii()
            and value.isdigit()
            and len(value) <= 3
            and int(value) <= 127
        ):
            profile = int(value)
            break
    # Profile 5 has no HDR10-compatible base layer and may lack all colour
    # tags. Other profiles can have an SDR-compatible base layer.
    hdr = profile == 5 or video.get("color_transfer") in ("smpte2084", "arib-std-b67")
    return hdr, profile


def is_hdr_video(probe: dict | None) -> bool:
    return video_hdr_info(probe)[0]
