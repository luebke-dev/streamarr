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
