"""Build HLS arguments without requiring a Docker or Kubernetes provider."""

import logging
from typing import Any

logger = logging.getLogger(__name__)


def _parse_bitrate(bitrate: str) -> int:
    """Parse a bitrate string like '128k' or '2000k' to integer kbps. Returns 0 on failure."""
    if not bitrate:
        return 0
    cleaned = bitrate.lower().rstrip("k")
    try:
        return int(cleaned)
    except ValueError:
        logger.warning("Invalid bitrate format: %s", bitrate)
        return 0


def _parse_resolution(resolution: str) -> tuple[int, int] | None:
    """Parse a resolution string like '1920x1080'. Returns (width, height) or None."""
    if not resolution or "x" not in resolution:
        return None
    try:
        width, height = resolution.split("x", 1)
        w, h = int(width), int(height)
        if w < 128 or h < 128 or w > 7680 or h > 4320:
            logger.warning("Resolution out of bounds: %sx%s", w, h)
            return None
        return w, h
    except ValueError:
        logger.warning("Invalid resolution format: %s", resolution)
        return None


def _escape_ffmpeg_path(path: str) -> str:
    """Escape a file path for use in FFmpeg filter expressions."""
    # FFmpeg filter syntax requires escaping \ : ' [ ]
    return path.replace("\\", "\\\\").replace("'", "'\\''").replace(":", "\\:")


def _append_hw_rate_control(
    cmd: list[str],
    *,
    video_bitrate: str | None,
    hw_type: str | None,
    quality: int,
) -> None:
    """Attach rate control to a hardware encoder command.

    Both knobs on the transcoding page have to reach the encoder: a
    configured bitrate caps the stream, otherwise the quality value is used.
    Neither was passed for any hardware encoder, so "Default Video Bitrate"
    and "Default CRF" were silent no-ops on every accelerated host and Intel
    QSV fell back to its own default of ICQ 23 - a 1080p episode then ran at
    ~11 Mbit/s with no cap, which starves a thin client connection and shows
    up as regular stalls rather than as an obviously broken stream.

    Bitrate and QSV's ``-global_quality`` are mutually exclusive modes
    (CBR/AVBR vs ICQ), hence the either/or.
    """
    if video_bitrate:
        bitrate_kbps = _parse_bitrate(video_bitrate)
        cmd.extend(
            [
                "-b:v",
                video_bitrate,
                "-maxrate",
                video_bitrate,
                "-bufsize",
                f"{bitrate_kbps * 2}k",
            ]
        )
        return

    if hw_type == "qsv":
        # QSV's global_quality is ICQ - the equivalent of x264's CRF.
        cmd.extend(["-global_quality", str(quality)])
    elif hw_type == "vaapi":
        cmd.extend(["-qp", str(quality)])
    elif hw_type == "nvenc":
        cmd.extend(["-rc", "vbr", "-cq", str(quality), "-b:v", "0"])


_SOFTWARE = {
    "h264": (["libx264", "-preset", "fast"], 23),
    "hevc": (["libx265", "-preset", "fast"], 28),
    "av1": (["libsvtav1", "-preset", "8", "-svtav1-params", "fast-decode=1"], 30),
    "vp9": (["libvpx-vp9", "-deadline", "realtime", "-cpu-used", "4"], 31),
}


def _video_encoder(cmd, codec, hw, bitrate, crf):
    if codec == "copy":
        cmd.extend(["-c:v", "copy", "-tag:v", "hvc1"])
        return
    if codec == "h265":
        codec = "hevc"
    if codec not in _SOFTWARE:
        codec = "h264"
    suffix = hw.get("encoder_suffix")
    if suffix and codec != "vp9":
        cmd.extend(["-c:v", codec + suffix])
        if hw.get("type") == "qsv":
            cmd.extend(["-preset", "medium"])
        elif hw.get("type") == "nvenc" and hw.get("fast_preset"):
            cmd.extend(["-preset", "p2"])
        default = 23 if codec == "h264" else 25
        _append_hw_rate_control(
            cmd,
            video_bitrate=bitrate,
            hw_type=hw.get("type"),
            quality=crf if crf is not None else default,
        )
    else:
        _software_encoder(cmd, codec, bitrate, crf)
    if codec == "hevc":
        cmd.extend(["-tag:v", "hvc1"])


def _software_encoder(cmd, codec, bitrate, crf):
    encoder, default = _SOFTWARE[codec]
    cmd.extend(["-c:v", *encoder])
    if bitrate:
        cmd.extend(["-b:v", bitrate])
        if codec == "h264":
            cmd.extend(
                ["-maxrate", bitrate, "-bufsize", f"{_parse_bitrate(bitrate) * 2}k"]
            )
    else:
        cmd.extend(["-crf", str(crf if crf is not None else default)])
        if codec == "vp9":
            cmd.extend(["-b:v", "0"])


def _video_filters(cmd, codec, hw_type, resolution, hdr_source, input_path, subtitle):
    filters = []
    size = _parse_resolution(resolution) if resolution else None
    tone_map = (
        hdr_source and codec == "h264" and hw_type in (None, "nvenc", "qsv", "vaapi")
    )
    if size:
        w, h = size
        even = ":force_divisible_by=2" if tone_map else ""
        filters.append(f"scale={w}:{h}:force_original_aspect_ratio=decrease{even}")
    if tone_map:
        filters.extend(
            [
                "format=yuv420p10le",
                "zscale=t=linear:npl=100",
                "format=gbrpf32le",
                "zscale=p=bt709",
                "tonemap=tonemap=hable:desat=2",
                "zscale=t=bt709:m=bt709:r=limited",
                "format=yuv420p",
            ]
        )
        cmd.extend(
            [
                "-colorspace",
                "bt709",
                "-color_primaries",
                "bt709",
                "-color_trc",
                "bt709",
                "-color_range",
                "tv",
            ]
        )
    if size:
        filters.append(f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2")
    upload = hw_type in ("qsv", "vaapi") and codec not in ("copy", "vp9")
    if upload:
        filters.append("format=nv12")
    if subtitle is not None:
        filters.append(f"subtitles='{_escape_ffmpeg_path(input_path)}':si={subtitle}")
    if upload:
        filters.append("hwupload=extra_hw_frames=64")
    if codec == "h264" and hw_type in (None, "nvenc"):
        cmd.extend(["-pix_fmt", "yuv420p"])
    if filters:
        cmd.extend(["-vf", ",".join(filters)])


def _input(cmd, path, threads, hw_type, position, audio_only, audio_index, node):
    if threads > 0:
        cmd.extend(["-threads", str(threads)])
    if not audio_only:
        if hw_type == "qsv":
            cmd.extend(["-init_hw_device", "qsv=qsv:hw", "-filter_hw_device", "qsv"])
        elif hw_type == "vaapi":
            cmd.extend(["-vaapi_device", node or "/dev/dri/renderD128"])
    if position is not None and position > 0:
        cmd.extend(["-ss", str(position)])
    cmd.extend(["-i", str(path)])
    if not audio_only:
        cmd.extend(["-map", "0:v:0"])
    cmd.extend(["-map", f"0:a:{max(0, audio_index or 0)}"])
    if audio_only:
        cmd.append("-vn")


def build_ffmpeg_command(
    input_path: str,
    rel_output: str,
    segment_pattern: str,
    hls_time: int,
    video_codec: str,
    audio_codec: str,
    video_bitrate: str | None,
    audio_bitrate: str,
    start_position: float | None,
    resolution: str | None,
    audio_stream_index: int | None,
    subtitle_stream_index: int | None,
    burn_subtitles: bool,
    hw_accel: dict[str, Any] | None = None,
    thread_count: int = 0,
    audio_only: bool = False,
    hdr_source: bool = False,
    default_crf: int | None = None,
) -> list[str]:
    """Build FFmpeg command for transcoding."""

    cmd: list[str] = []
    hw = hw_accel or {}
    _input(
        cmd,
        input_path,
        thread_count,
        hw.get("type"),
        start_position,
        audio_only,
        audio_stream_index,
        next(
            (d for d in hw.get("devices", []) if d.startswith("/dev/dri/renderD")), None
        ),
    )
    if not audio_only:
        subtitle = (
            subtitle_stream_index
            if burn_subtitles
            and subtitle_stream_index is not None
            and subtitle_stream_index >= 0
            else None
        )
        if subtitle is not None and video_codec == "copy":
            video_codec = "h264"
        _video_encoder(cmd, video_codec, hw, video_bitrate, default_crf)
        _video_filters(
            cmd,
            video_codec,
            hw.get("type"),
            resolution,
            hdr_source,
            input_path,
            subtitle,
        )
    hls_time = max(2, min(60, hls_time))
    if audio_codec == "copy":
        cmd.extend(["-c:a", "copy"])
    elif audio_codec == "opus":
        cmd.extend(["-c:a", "libopus", "-b:a", audio_bitrate])
    elif audio_codec == "mp3":
        cmd.extend(["-c:a", "libmp3lame", "-b:a", audio_bitrate])
    else:  # Default to aac
        cmd.extend(["-c:a", "aac", "-b:a", audio_bitrate])

    # Always set to stereo for compatibility
    cmd.extend(["-ac", "2"])

    # HLS output settings
    cmd.extend(
        [
            "-f",
            "hls",
            "-hls_time",
            str(hls_time),
            "-hls_playlist_type",
            "event",
            "-hls_flags",
            "independent_segments+append_list",
            "-hls_segment_filename",
            segment_pattern,
            rel_output,
        ]
    )

    return cmd
