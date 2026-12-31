"""Transcode budgets are based on the output, in decimal kbit/s."""

import pytest

from streamarr.modules.transcoding.bitrate import (
    exceeds_stream_bitrate,
    video_ceiling_kbps,
)


@pytest.mark.parametrize(
    ("codec", "resolution", "width", "height", "fps", "expected"),
    [
        ("h264", None, 3840, 1740, "24000/1001", 30000),
        ("h264", None, 1080, 1920, 30, 8000),
        ("h264", "1080p", 3840, 2160, "60/1", 12000),
        ("h264", "1440p", 3840, 2160, 120, 24000),
        ("h264", "720p", 3840, 2160, "0/0", 4000),
        ("h264", "480p", 1920, 1080, "unknown", 2000),
        ("hevc", None, 3840, 2160, 24, 19500),
        ("h265", "4k", 3840, 2160, None, 19500),
        ("vp9", None, 1920, 800, "30000/1001", 5200),
        ("av1", "4k", 3840, 2160, 60, 24750),
        ("h264", None, None, None, None, 8000),
    ],
)
def test_encoder_ceiling(codec, resolution, width, height, fps, expected):
    assert video_ceiling_kbps(codec, resolution, width, height, fps) == expected


def test_compare_scanned_container_kbps_with_client_bps():
    assert exceeds_stream_bitrate(8000, 4_000_000)
    assert not exceeds_stream_bitrate(8000, 8_000_000)
    assert not exceeds_stream_bitrate(None, 4_000_000)
    assert not exceeds_stream_bitrate(8000, None)
