import pytest

from streamarr.modules.playback.services.session import _is_hdr_video, _video_hdr_info


def test_hdr_detection():
    assert _is_hdr_video({"video_streams": [{"color_transfer": "smpte2084"}]})
    assert _is_hdr_video(
        {"streams": [{"codec_type": "video", "color_transfer": "arib-std-b67"}]}
    )
    assert not _is_hdr_video(
        {"video_streams": [{"pix_fmt": "yuv420p10le", "color_transfer": "bt709"}]}
    )
    assert not _is_hdr_video(None)


@pytest.mark.parametrize("profile", [5, "5"])
def test_dolby_vision_profile_5_without_standard_colour_tags(profile):
    video = {
        "codec_type": "video",
        "color_transfer": None,
        "color_space": None,
        "side_data_list": [
            {"side_data_type": "Display Matrix"},
            {"side_data_type": "DOVI configuration record", "dv_profile": profile},
        ],
    }
    for data in [
        video,
        {"video_streams": [video]},
        {"streams": [{"codec_type": "audio"}, video]},
    ]:
        assert _video_hdr_info(data) == (True, 5)
        assert _is_hdr_video(data)


def test_only_the_mapped_video_and_its_colour_tags_count():
    assert _video_hdr_info(
        {"video_streams": [{"side_data_list": None}, {"dv_profile": 5}]}
    ) == (False, None)
    assert _video_hdr_info({"side_data_list": [None, {"dv_profile": -1}]}) == (
        False,
        None,
    )
    assert _video_hdr_info({"dv_profile": 8, "color_transfer": "bt709"}) == (False, 8)
    assert _video_hdr_info({"dv_profile": 8, "color_transfer": "smpte2084"}) == (
        True,
        8,
    )
