"""HLS integration with a short local, synthetic source."""

import json
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor

import pytest

from streamarr.modules.transcoding.services.ffmpeg_command import build_ffmpeg_command


def command(**overrides):
    options = dict(
        input_path="clip.mkv",
        rel_output="out.m3u8",
        segment_pattern="part_%03d.ts",
        hls_time=2,
        video_codec="h264",
        audio_codec="aac",
        video_bitrate=None,
        audio_bitrate="96k",
        start_position=None,
        resolution="320x180",
        audio_stream_index=0,
        subtitle_stream_index=None,
        burn_subtitles=False,
        thread_count=1,
    )
    return build_ffmpeg_command(**(options | overrides))


def test_audio_only_does_not_apply_video_filters():
    args = command(
        audio_only=True, hdr_source=True, burn_subtitles=True, subtitle_stream_index=0
    )
    assert "-vn" in args
    assert "-vf" not in args and "-c:v" not in args


def test_qsv_subtitles_before_upload():
    args = command(
        hw_accel={"type": "qsv", "encoder_suffix": "_qsv"},
        hdr_source=True,
        burn_subtitles=True,
        subtitle_stream_index=0,
        video_codec="copy",
    )
    filters = args[args.index("-vf") + 1]
    assert (
        filters.index("tonemap=")
        < filters.index("subtitles=")
        < filters.index("hwupload=")
    )
    assert filters.count("scale=320:180") == 1
    assert "h264_qsv" in args


@pytest.mark.skipif(
    not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="needs FFmpeg"
)
def test_local_hls_round_trip(tmp_path):
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(_round_trip, [tmp_path / str(i) for i in range(4)]))


def _round_trip(tmp_path):
    tmp_path.mkdir()

    def run(*args):
        return subprocess.check_output(args, cwd=tmp_path, timeout=30)

    run(
        "ffmpeg",
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        "testsrc2=size=480x270:rate=12",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=440",
        "-t",
        "2",
        "-threads",
        "1",
        "-c:v",
        "ffv1",
        "-c:a",
        "pcm_s16le",
        "clip.mkv",
    )
    run("ffmpeg", "-v", "error", *command(start_position=0.25))
    result = run("ffprobe", "-v", "error", "-show_streams", "-of", "json", "out.m3u8")
    video, audio = json.loads(result)["streams"]
    assert (video["codec_name"], video["width"], video["height"]) == ("h264", 320, 180)
    assert audio["codec_name"] == "aac" and audio["channels"] == 2
    run("ffmpeg", "-v", "error", "-xerror", "-i", "out.m3u8", "-f", "null", "-")


@pytest.mark.asyncio
async def test_nvenc_pressure_uses_encoder_then_active_jobs(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from streamarr.modules.computing.services import computing

    service = AsyncMock()
    service.get_all_sessions.return_value = [
        SimpleNamespace(video_codec=name) for name in ("copy", None, "h264")
    ]
    monkeypatch.setattr(computing, "_encoder_load", lambda: 81)
    assert await computing._nvenc_busy(service)
    monkeypatch.setattr(computing, "_encoder_load", lambda: 20)
    assert not await computing._nvenc_busy(service)
    service.get_all_sessions.assert_not_called()
    monkeypatch.setattr(computing, "_encoder_load", lambda: None)
    assert not await computing._nvenc_busy(service)
    service.get_all_sessions.return_value.append(SimpleNamespace(video_codec="hevc"))
    assert await computing._nvenc_busy(service)
    hw = {"type": "nvenc", "encoder_suffix": "_nvenc", "fast_preset": True}
    args = command(hw_accel=hw, video_bitrate="3000k")
    assert args[args.index("-preset") + 1] == "p2"
    assert args[args.index("-maxrate") + 1] == "3000k"
    assert "-preset" not in command(hw_accel=hw, video_codec="copy", resolution=None)
