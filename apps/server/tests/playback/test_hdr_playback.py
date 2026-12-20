import pytest

from streamarr.modules.computing.services.computing import ComputingService
from streamarr.modules.playback.services.session import _is_hdr_video


def test_hdr_detection():
    assert _is_hdr_video({"video_streams": [{"color_transfer": "smpte2084"}]})
    assert _is_hdr_video(
        {"streams": [{"codec_type": "video", "color_transfer": "arib-std-b67"}]}
    )
    assert not _is_hdr_video(
        {"video_streams": [{"pix_fmt": "yuv420p10le", "color_transfer": "bt709"}]}
    )
    assert not _is_hdr_video(None)


@pytest.mark.parametrize("hardware", [None, "nvenc", "qsv"])
def test_hdr_to_sdr(hardware):
    service = ComputingService(None)
    options = {
        "input_path": "/library/test.mkv",
        "rel_output": "/temp/index.m3u8",
        "segment_pattern": "/temp/%03d.ts",
        "hls_time": 10,
        "audio_codec": "aac",
        "video_bitrate": None,
        "audio_bitrate": "128k",
        "start_position": 334,
        "resolution": "1920x1080",
        "audio_stream_index": None,
        "subtitle_stream_index": None,
        "burn_subtitles": False,
        "hw_accel": {"type": hardware} if hardware else None,
    }
    cmd = service._build_ffmpeg_command(**options, video_codec="h264", hdr_source=True)
    filters = cmd[cmd.index("-vf") + 1]
    assert (
        filters.index("scale=")
        < filters.index("t=linear")
        < filters.index("tonemap=")
        < filters.index("pad=")
    )
    assert cmd[cmd.index("-color_trc") + 1] == "bt709"
    assert cmd[cmd.index("-color_range") + 1] == "tv"
    if hardware == "qsv":
        assert filters.index("tonemap=") < filters.index("hwupload")
    for codec, hdr in [("copy", True), ("h264", False)]:
        other = service._build_ffmpeg_command(
            **options, video_codec=codec, hdr_source=hdr
        )
        assert "tonemap" not in " ".join(other)
        assert "-color_trc" not in other
