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


@pytest.mark.parametrize("kind", ["movies", "shows"])
def test_scoring_preferences_keep_defaults_until_explicitly_overridden(kind):
    from streamarr.modules.acquisition.schemas.scoring import (
        MovieScoringConfig,
        ShowScoringConfig,
    )

    schema = MovieScoringConfig if kind == "movies" else ShowScoringConfig
    defaults = schema().model_dump(by_alias=True)
    metadata = {"resolution": "1080p", "source": "web-dl", "release_group": "deflate"}
    score = video_score(kind, metadata, defaults)
    assert video_score(kind, metadata, {"user_languages": ["de"]}) == score
    assert (
        video_score(kind, metadata, {"trusted_groups": []})
        == score - defaults["trusted_group_bonus"]
    )
    assert video_score(kind, metadata, {"blocked_groups": ["Deflate"]}) is None
