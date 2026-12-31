"""Regression cases for indexer dates and library scoring."""

from datetime import UTC, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from streamarr.modules.acquisition.services.release_matcher import ReleaseMatcher
from streamarr.modules.acquisition.services.release_rules import ready_at
from streamarr.modules.libraries.types.base import LibraryBase
from streamarr.modules.libraries.types.games import GameLibraryPlugin
from streamarr.modules.libraries.types.movies import MovieLibraryPlugin
from streamarr.modules.libraries.types.quality import parse_quality
from streamarr.modules.libraries.types.shows import ShowLibraryPlugin
from streamarr.shared.dates import publication_time


@pytest.mark.parametrize(
    "value",
    [
        "Tue, 02 Jan 2024 01:00:00 +0100",
        "2024-01-02T00:00:00Z",
        "2024-01-02",
        datetime(2024, 1, 2),
    ],
)
def test_same_release_in_different_indexer_formats(value):
    release = {"pubDate": value}
    assert publication_time(release) == datetime(2024, 1, 2, tzinfo=UTC)
    assert LibraryBase.score_release_age(release, {"max_retention_days": 1}) == -1000
    assert (
        ReleaseMatcher.should_reject_release(
            release, media_release_date="2024-01-16T02:00:00+02:00"
        )
        is None
    )
    assert (
        ReleaseMatcher.should_reject_release(
            release, media_release_date="2024-01-16T02:00:01+02:00"
        )
        == "release_too_old_for_media"
    )


@pytest.mark.parametrize("date", [None, {}, "bad date", "0001-01-01T00:00:00+10:00"])
def test_invalid_date_is_neutral(date):
    assert LibraryBase.score_release_age({"publish_date": date}) == 0
    assert publication_time(
        {"publish_date": date, "pubDate": "2024-01-02"}
    ) == datetime(2024, 1, 2, tzinfo=UTC)


def test_delay_respects_timezone():
    stamp = datetime.now(UTC)
    release = SimpleNamespace(
        links=[SimpleNamespace(blacklisted_reason=None, link_type="nzb")],
        publish_date=stamp.astimezone(timezone(timedelta(hours=3))),
    )
    assert ready_at(release, SimpleNamespace(usenet_delay=20)) == stamp + timedelta(
        minutes=20
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("plugin", [MovieLibraryPlugin, ShowLibraryPlugin])
async def test_user_language_cannot_override_allowed_languages(plugin):
    score = plugin().score_release
    prefs = {"allowed_languages": ["de"], "user_languages": ["en"]}
    metadata = {"resolution": "1080p", "source": "bluray"}
    assert await score(dict(metadata, languages=["en"]), prefs) == 0
    assert await score(dict(metadata, languages=["de"]), prefs) > 0
    assert await score(dict(metadata, languages=["multi"]), prefs) > 0


@pytest.mark.parametrize(
    ("source", "resolution", "expected"),
    [
        ("dvd", "", "dvd"),
        ("dvd", "576p", "dvd"),
        ("bluray", "", "bluray-1080p"),
        ("remux", "720p", "bluray-720p"),
        ("remux", "4320p", "remux-2160p"),
        ("web", "", "sdtv"),
        ("", "1080p", "unknown"),
        ("unclassified", "2160p", "unknown"),
        ("web-dl", "1080p", "webdl-1080p"),
        ("cam", "1080p", "cam"),
    ],
)
def test_video_rungs(source, resolution, expected):
    assert parse_quality({"source": source, "resolution": resolution}).id == expected


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Feature.2026.1080p.NLSubs", "unknown"),
        ("Feature.2026.1080p.WEB-DL.AAC", "webdl-1080p"),
        ("Feature.2026.1080p.HDCAM", "cam"),
    ],
)
def test_video_rungs_for_partial_indexer_metadata(title, expected):
    assert parse_quality({"resolution": "1080p"}, title=title).id == expected


@pytest.mark.asyncio
async def test_game_group_scores_are_case_insensitive():
    score = GameLibraryPlugin().score_release
    assert await score({"release_group": "TiNYiSO"}) == await score(
        {"release_group": "GOG"}
    )
