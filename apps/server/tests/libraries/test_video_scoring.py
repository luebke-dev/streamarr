import pytest
from streamarr.modules.libraries.types.video_scoring import video_score


@pytest.mark.parametrize("kind,expected", [("movies", 53), ("shows", 62)])
def test_media_defaults_and_overrides(kind, expected):
    video = dict(
        resolution="1080p",
        source="web-dl",
        video_codec="h264",
        audio_codecs=["aac", "ac3"],
        release_group="test",
    )
    assert video_score(kind, video, None) == expected
    assert video_score(kind, video, {"blocked_groups": ["TEST"]}) is None
    assert (
        video_score(kind, video, {"trusted_groups": ["TEST"], "trusted_group_bonus": 2})
        == expected + 2
    )
