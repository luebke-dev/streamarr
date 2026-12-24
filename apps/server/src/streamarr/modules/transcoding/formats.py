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


def capped_resolution(requested: str | None, limit: str | None) -> str | None:
    """Keep smaller custom sizes on both initial playback and seek."""
    if (
        requested
        and limit in VIDEO_SIZES
        and not fits(output_dimensions(requested), limit)
    ):
        return ffmpeg_size(limit)
    return requested
