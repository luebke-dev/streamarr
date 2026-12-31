"""Video transcode ceilings. The encoder can spend less on simple scenes."""

from streamarr.modules.transcoding.formats import nominal_height, output_dimensions

# Peak kbit/s for H.264 at film/TV frame rates, indexed by output tier.
_VIDEO_KBPS = {480: 2_000, 720: 4_000, 1080: 8_000, 1440: 16_000, 2160: 30_000}
_CODEC_PERCENT = {"hevc": 65, "h265": 65, "vp9": 65, "av1": 55}


def _fps_factor(value: object) -> float:
    """Allow more bits for high frame rates, ignoring missing or invalid probes."""
    numerator, _, denominator = str(value).partition("/")
    try:
        fps = float(numerator) / float(denominator or 1)
    except (ValueError, ZeroDivisionError, OverflowError):
        return 1.0
    if not 30 < fps <= 240:
        return 1.0
    return min(1.5, 1 + (fps - 30) / 60)


def video_ceiling_kbps(
    codec: str,
    resolution: str | None,
    width: int | None,
    height: int | None,
    frame_rate: object,
) -> int:
    """Use the negotiated output size, or the original frame for unscaled video."""
    size = output_dimensions(resolution)
    if size:
        width, height = size
    if width and height and width < height:
        width, height = height, width
    tier = nominal_height(height, width) or 1080
    base = next(
        (rate for h, rate in _VIDEO_KBPS.items() if tier <= h), _VIDEO_KBPS[2160]
    )
    return round(
        base * _CODEC_PERCENT.get(codec.lower(), 100) / 100 * _fps_factor(frame_rate)
    )


def exceeds_stream_bitrate(source_kbps: int | None, limit_bps: int | None) -> bool:
    """The media scanner stores container kbit/s. Device limits are in bit/s."""
    return bool(limit_bps and source_kbps and source_kbps * 1000 > limit_bps)
