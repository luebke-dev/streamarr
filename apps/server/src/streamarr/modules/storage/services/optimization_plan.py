"""Storage policy and checks for permanent copies, independent of the job transport."""

from __future__ import annotations

import math
from fractions import Fraction
from pathlib import Path
from typing import Any

from streamarr.modules.acquisition.parsers.release_parser import ReleaseParser
from streamarr.modules.libraries.schemas.library import FavoriteOptimizationPolicy
from streamarr.modules.transcoding.formats import (
    RESOLUTION_HEIGHTS,
    VIDEO_SIZES,
    fits,
    video_name,
)
from streamarr.shared.media_languages import language_code

CONTAINERS = {".mkv": "mkv", ".mp4": "mp4", ".m4v": "mp4"}
# Audio descriptions, attachments, chapters and untagged audio
# are never targeted by language-based cleanup.
_ACCESSIBLE = ("visual_impaired", "hearing_impaired", "descriptions", "original")


def preferred_release(release, policy: FavoriteOptimizationPolicy) -> bool:
    """Match only known attributes. The library's normal eligibility rules still apply."""
    if policy.video_codec != "keep":
        codec = ReleaseParser.extract_video_codec(release.title)
        if not codec or video_name(codec) != video_name(policy.video_codec):
            return False
    if limit := RESOLUTION_HEIGHTS.get(policy.max_resolution):
        height = ReleaseParser.release_height(release)
        if not height or height > limit:
            return False
    if policy.audio_languages:
        tags = (release.release_metadata or {}).get(
            "languages"
        ) or ReleaseParser.extract_languages(release.title)
        if not isinstance(tags, list) or not set(policy.audio_languages).issubset(
            {language_code(tag) for tag in tags if isinstance(tag, str)}
        ):
            return False
    return True


def fits_storage_target(direct, best, policy: FavoriteOptimizationPolicy) -> bool:
    """Never prefer a smaller release than the best choice capped at the requested size."""
    best_height = ReleaseParser.release_height(best)
    if not best_height:
        return direct is best
    limit = RESOLUTION_HEIGHTS.get(policy.max_resolution, best_height)
    return (ReleaseParser.release_height(direct) or 0) >= min(limit, best_height)


def direct_upgrade(file, release, policy: FavoriteOptimizationPolicy) -> bool:
    if not (
        policy.enabled and policy.upgrade_optimized and policy.video_codec != "keep"
    ):
        return False
    if release.guid == file.source_release_guid or not preferred_release(
        release, policy
    ):
        return False
    return (ReleaseParser.release_height(release) or 0) >= (file.height or 1)


def _tag(stream: dict, key: str) -> str:
    return str((stream.get("tags") or {}).get(key) or "").strip()


def _language(stream: dict) -> str | None:
    return language_code(_tag(stream, "language"))


def _audio_to_drop(streams: list[dict], languages: list[str]) -> list[int]:
    tracks = [stream for stream in streams if stream["codec_type"] == "audio"]
    if not tracks or len(tracks) > 64:
        raise ValueError("Invalid audio layout")
    if not languages or not any(_language(track) in languages for track in tracks):
        return []
    return [
        i
        for i, track in enumerate(tracks)
        if _language(track)
        and _language(track) not in languages
        and not any((track.get("disposition") or {}).get(key) for key in _ACCESSIBLE)
    ]


def _subtitles_to_drop(
    streams: list[dict], policy: FavoriteOptimizationPolicy
) -> list[int]:
    tracks = [stream for stream in streams if stream["codec_type"] == "subtitle"]
    if len(tracks) > 256:
        raise ValueError("Unexpected subtitle count")
    if policy.subtitle_mode == "none":
        return list(range(len(tracks)))
    if policy.subtitle_mode == "all" or not policy.subtitle_languages:
        return []
    return [
        i
        for i, track in enumerate(tracks)
        if _language(track)
        and _language(track) not in policy.subtitle_languages
        and not (track.get("disposition") or {}).get("forced")
    ]


def _seconds(probe: dict) -> float:
    seconds = float(probe["format"].get("duration") or 0)
    if not math.isfinite(seconds) or seconds <= 0:
        raise ValueError("Unknown duration")
    return seconds


def _video(probe: dict) -> dict:
    videos = [s for s in probe["streams"] if s["codec_type"] == "video"]
    if len(videos) != 1 or (videos[0].get("disposition") or {}).get("attached_pic"):
        raise ValueError("A single video track is required")
    return videos[0]


def dimensions(probe: dict) -> tuple[int, int]:
    video = _video(probe)
    size = int(video["width"]), int(video["height"])
    if min(size) < 1:
        raise ValueError("Missing video dimensions")
    return size


def _resize(size: tuple[int, int], maximum: str) -> str | None:
    if maximum not in VIDEO_SIZES or fits(size, maximum):
        return None
    width, height = size
    x, y = VIDEO_SIZES[maximum]
    if height > width:
        x, y = y, x
    # Fit the frame without adding a letterbox to the permanent copy.
    factor = min(x / width, y / height)
    return f"{int(width * factor) // 2 * 2}x{int(height * factor) // 2 * 2}"


def _variable_rate(video: dict) -> bool:
    average, nominal = video.get("avg_frame_rate"), video.get("r_frame_rate")
    if average is None or nominal is None:
        return False
    try:
        measured, declared = Fraction(average), Fraction(nominal)
        return measured <= 0 or declared <= 0 or abs(measured / declared - 1) > 0.005
    except (ValueError, TypeError, ZeroDivisionError, OverflowError):
        return True


def _sensitive(video: dict) -> bool:
    # Preserve HDR, high bit depth, interlacing, rotation and non-square
    # pixels. The tone mapper used for playback is intentionally not used here.
    return (
        video.get("color_transfer") in ("smpte2084", "arib-std-b67")
        or video.get("color_primaries") == "bt2020"
        or video.get("pix_fmt") not in {"yuv420p", "yuvj420p", "nv12"}
        or video.get("field_order") not in ("unknown", "progressive", None)
        or video.get("sample_aspect_ratio") not in ("1:1", "N/A", None)
        or _variable_rate(video)
        or bool(video.get("side_data_list"))
        or _tag(video, "rotate") != ""
    )


def plan(
    path: str, probe: dict, policy: FavoriteOptimizationPolicy
) -> dict[str, Any] | None:
    """Use a lossless remux if all that needs changing is the audio selection."""
    container = CONTAINERS.get(Path(path).suffix.lower())
    if not policy.enabled or not container:
        return None
    _seconds(probe)
    video = _video(probe)
    codec = video_name(video["codec_name"])
    drop = _audio_to_drop(probe["streams"], policy.audio_languages)
    subtitles = _subtitles_to_drop(probe["streams"], policy)
    resolution = _resize(dimensions(probe), policy.max_resolution)
    target = codec if policy.video_codec == "keep" else video_name(policy.video_codec)
    change = target != codec or bool(resolution)
    if change and (_sensitive(video) or target not in {"h264", "h265", "av1"}):
        change = False
        resolution = None
    if not (change or drop or subtitles):
        return None
    return {
        "video_codec": ("hevc" if target == "h265" else target) if change else "copy",
        "resolution": resolution,
        "container": container,
        "remove_audio": drop,
        "remove_subtitles": subtitles,
        "minimum_savings": policy.minimum_savings,
    }


def remux_only(task: dict) -> dict | None:
    if task["video_codec"] == "copy" or not (
        task["remove_audio"] or task["remove_subtitles"]
    ):
        return None
    return {**task, "video_codec": "copy", "resolution": None}


def enough_space_saved(task: dict, before: int, after: int) -> bool:
    if not 0 < after < before:
        return False
    return (
        task["video_codec"] == "copy"
        or (before - after) * 100 >= before * task["minimum_savings"]
    )


def _kept_streams(probe: dict, task: dict | None = None) -> list[tuple]:
    indices = {"audio": 0, "subtitle": 0}
    result = []
    for stream in probe["streams"]:
        kind = stream["codec_type"]
        if kind == "video":
            continue
        if kind in indices and task:
            indices[kind] += 1
            if (
                indices[kind] - 1
                in task["remove_audio" if kind == "audio" else "remove_subtitles"]
            ):
                continue
        flags = stream.get("disposition") or {}
        result.append(
            (
                kind,
                stream["codec_name"],
                _language(stream) or _tag(stream, "language"),
                stream.get("channels"),
                stream.get("sample_rate"),
                _tag(stream, "title"),
                _tag(stream, "filename"),
                tuple(bool(flags.get(k)) for k in (*_ACCESSIBLE, "forced")),
            )
        )
    return result


def _chapters_match(before: dict, after: dict) -> bool:
    a, b = before.get("chapters") or [], after.get("chapters") or []
    return len(a) == len(b) and all(
        _tag(x, "title") == _tag(y, "title")
        and abs(float(x["start_time"]) - float(y["start_time"])) < 0.25
        and abs(float(x["end_time"]) - float(y["end_time"])) < 0.25
        for x, y in zip(a, b, strict=True)
    )


def verify(
    before: dict, after: dict, task: dict, original_size: int, output_size: int
) -> None:
    """The runner has already decoded all frames. Verify the intended content as well."""
    if not (
        enough_space_saved(task, original_size, output_size)
        and int(after["format"]["size"]) == output_size
    ):
        raise ValueError("No space saved")
    if abs(_seconds(after) - _seconds(before)) > min(
        1.0, max(0.15, _seconds(before) * 0.002)
    ):
        raise ValueError("Duration changed")
    if _kept_streams(before, task) != _kept_streams(after):
        raise ValueError("Tracks changed")
    if not _chapters_match(before, after):
        raise ValueError("Chapters changed")
    video, result = _video(before), _video(after)
    expected = task["video_codec"]
    if expected == "copy":
        expected = video["codec_name"]
        for key in ("pix_fmt", "color_transfer", "color_primaries", "color_space"):
            if result.get(key) != video.get(key):
                raise ValueError("Video metadata changed")
    if (
        video.get("avg_frame_rate")
        and result.get("avg_frame_rate")
        and expected != video["codec_name"]
    ):
        if _variable_rate(
            {
                "avg_frame_rate": result["avg_frame_rate"],
                "r_frame_rate": video["avg_frame_rate"],
            }
        ):
            raise ValueError("Frame rate changed")
    if video_name(result["codec_name"]) != video_name(expected):
        raise ValueError("Unexpected codec")
    size = dimensions(before)
    if task["resolution"]:
        width, height = task["resolution"].split("x")
        size = int(width), int(height)
    if dimensions(after) != size:
        raise ValueError("Unexpected dimensions")
