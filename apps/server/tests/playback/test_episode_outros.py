import json
import math
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest

from streamarr.modules.media.models.media import MediaFile, MediaItem, MediaType
from streamarr.modules.music.services.chromaprint import ChromaprintService
from streamarr.modules.playback.services.outro import detect_outro


def _blackdetect(*fades):
    return "\n".join(
        f"[blackdetect @ 0] black_start:{start} black_end:{end} black_duration:{end - start:.3f}"
        for start, end in fades
    ).encode()


async def _analyze(
    duration, output, *, chapters=None, extra_data=None, expected_end=None
):
    episode = MediaItem(
        guid=uuid4(),
        media_type=MediaType.EPISODES,
        title="Episode",
        extra_data=extra_data,
        files=[
            MediaFile(
                file_path="/library/shows/episode.mkv",
                duration=duration,
                probe_data=json.dumps({"chapters": chapters}) if chapters else None,
            )
        ],
    )
    computing = AsyncMock()
    computing.analyze.return_value = output
    markers = AsyncMock()
    with patch(
        "streamarr.modules.music.services.chromaprint.ComputingService"
    ) as provider:
        provider.return_value.__aenter__.return_value = computing
        count = await ChromaprintService(AsyncMock())._outro_markers(
            [episode], episode.guid, markers
        )
    if not count:
        markers.create_marker.assert_not_awaited()
        return None
    markers.create_marker.assert_awaited_once()
    guid, marker = markers.create_marker.await_args.args
    assert guid == episode.guid
    assert marker.marker_type == "outro"
    assert marker.end_seconds == pytest.approx(expected_end or duration, abs=0.001)
    if computing.analyze.await_count:
        seek = max(0, int(duration) - 300)
        computing.analyze.assert_awaited_once_with(
            episode.files[0].file_path,
            "blackdetect",
            start=seek,
            duration=math.ceil(duration - seek),
        )
    return marker.start_seconds


@pytest.mark.asyncio
@pytest.mark.parametrize("with_chapters", [True, False])
@pytest.mark.parametrize(
    ("duration", "opening", "slate", "chapter"),
    [
        (2896.149, (159.925, 163.512), (277.959, 283.006), 2756.754),
        (3116.619, (161.605, 165.192), (278.847, 283.685), 2978.434),
    ],
)
async def test_episode_credits_start_before_the_end_card(
    duration, opening, slate, chapter, with_chapters
):
    chapters = [
        {"start_time": "0", "end_time": str(chapter)},
        {
            "start_time": str(chapter),
            "end_time": str(duration - 0.05),
            "tags": {"title": "Chapter 7"},
        },
    ]
    marker = await _analyze(
        duration,
        _blackdetect((25.5, 26.1), opening, slate, (299, 300)),
        chapters=chapters if with_chapters else None,
    )
    expected = chapter if with_chapters else int(duration) - 300 + opening[0]
    assert marker == pytest.approx(expected, abs=0.001)


@pytest.mark.asyncio
async def test_chapterless_single_fade_uses_actual_seek_offset():
    assert await _analyze(1400.75, _blackdetect((241.5, 242))) == 1341.5


@pytest.mark.asyncio
@pytest.mark.parametrize("duration", [840, 2400.2, 4140.85])
async def test_chapterless_fades_around_a_short_credit_sequence(duration):
    output = _blackdetect((215, 215.3), (243, 246), (285, 289), (298, 300))
    assert await _analyze(duration, output) == int(duration) - 57


@pytest.mark.asyncio
async def test_short_episode_limits_detection_to_its_end():
    assert await _analyze(240.5, _blackdetect((51, 52))) is None
    assert await _analyze(240.5, _blackdetect((51, 52), (218, 223))) == 218
    chapter = {"start_seconds": 98, "title": "End Titles"}
    assert await _analyze(110, b"", extra_data={"chapters": [chapter]}) == 98


@pytest.mark.asyncio
async def test_repeated_long_black_runs_with_brief_gaps():
    # Dark title cards interleaved with shorter brighter cards and a final slate.
    output = _blackdetect((220, 235), (241, 242), (249, 261), (278, 279))
    assert await _analyze(1600, output) == 1520


@pytest.mark.asyncio
async def test_a_single_black_screen_or_separate_scenes_are_not_a_roll():
    for fades in (
        [(220, 235), (241, 242), (278, 279)],
        [(200, 212), (240, 252), (278, 279)],
        [(154, 166), (176, 191), (278, 279)],
    ):
        assert await _analyze(1600, _blackdetect(*fades)) == 1578


@pytest.mark.asyncio
async def test_outro_uses_end_card_cluster_not_last_second():
    events = [(150, 151), (261, 269), (271, 273), (275, 278), (299, 300)]
    assert await _analyze(2650, _blackdetect(*events)) == 2611
    assert await _analyze(2650, _blackdetect(events[-1])) is None


@pytest.mark.asyncio
async def test_do_not_extend_movie_credits_across_a_scene():
    computing = AsyncMock()
    computing.analyze.return_value = _blackdetect((160, 164), (278, 282))
    assert await detect_outro(computing, "/movies/test.mkv", 1400) == (1378, 1400)


@pytest.mark.asyncio
@pytest.mark.parametrize("title", ["End Credits", "Abspann", "Credits"])
async def test_named_final_credits_work_without_fades(title):
    chapter = {"start_seconds": 1281.75, "title": title}
    assert await _analyze(1400, b"", extra_data={"chapters": [chapter]}) == 1281.75


@pytest.mark.asyncio
@pytest.mark.parametrize("duration, start", [(1200, 1192), (3600, 3240), (2400, 2180)])
async def test_named_credit_chapter_can_outlast_the_video_analysis_window(
    duration, start
):
    chapter = {
        "start_time": str(start),
        "end_time": str(duration),
        "tags": {"title": "Credits"},
    }
    assert await _analyze(duration, b"", chapters=[chapter]) == start


@pytest.mark.asyncio
@pytest.mark.parametrize("start", [0, 15, 650, 1400, 1500])
async def test_ignore_implausible_named_chapters(start):
    chapter = {"start_time": str(start), "tags": {"title": "End Credits"}}
    assert await _analyze(1400, b"", chapters=[chapter]) is None


@pytest.mark.asyncio
async def test_no_blind_skip_of_last_chapter_or_unrelated_scene_fade():
    chapter = {"start_time": "1280", "end_time": "1400", "tags": {"title": "Chapter 6"}}
    assert await _analyze(1400, b"", chapters=[chapter]) is None
    assert await _analyze(1400, _blackdetect((299, 300)), chapters=[chapter]) is None
    assert await _analyze(1400, _blackdetect((180, 180.4), (278, 282))) == 1378
    assert await _analyze(1400, _blackdetect((160, 164), (235, 239))) == 1335
    assert (
        await _analyze(1400, _blackdetect((160, 164), (278, 282)), chapters=[chapter])
        == 1378
    )


@pytest.mark.asyncio
async def test_nonterminal_or_malformed_chapters_do_not_disable_detection():
    for bad in (
        {"start_time": "1261", "end_time": "1300", "tags": {"title": "Credits"}},
        {"start_time": "bogus", "tags": "invalid"},
        {"start_time": "1250", "tags": "invalid"},
        {"start_time": "nan", "tags": {"title": "Credits"}},
        {"start_time": "-1"},
    ):
        assert await _analyze(1400, _blackdetect((235, 239)), chapters=[bad]) == 1335


@pytest.mark.asyncio
async def test_protect_post_credits_scene_and_respect_edited_chapters():
    output = _blackdetect((160, 164), (278, 282))
    file_chapters = [{"start_time": "1261", "tags": {"title": "End Credits"}}]
    edited = {"chapters": [{"start_seconds": 1379, "title": "Post-Credits Scene"}]}
    assert (
        await _analyze(1400, output, chapters=file_chapters, extra_data=edited) is None
    )
    assert (
        await _analyze(
            1400, output, chapters=file_chapters, extra_data={"chapters": []}
        )
        == 1260
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("next_title", ["Vorschau", "Post-Credits Scene", "Chapter 15"])
@pytest.mark.parametrize("end", [None, "1375.8"])
async def test_named_credits_stop_before_the_next_chapter(next_title, end):
    chapters = [
        {"start_time": "1300", "end_time": end, "tags": {"title": "Credits"}},
        {"start_time": "1375.8", "end_time": "1400", "tags": {"title": next_title}},
    ]
    assert await _analyze(1400, b"", chapters=chapters, expected_end=1375.8) == 1300


@pytest.mark.asyncio
async def test_no_skip_across_overlapping_or_conflicting_chapters():
    chapters = [
        {"start_time": "1300", "end_time": "1399", "tags": {"title": "Credits"}},
        {"start_time": "1375.8", "end_time": "1400", "tags": {"title": "Preview"}},
    ]
    assert (
        await _analyze(1400, _blackdetect((201, 202), (277, 288)), chapters=chapters)
        is None
    )


@pytest.mark.asyncio
async def test_ignore_chapter_stubs_after_end_of_file():
    chapters = [
        {"start_time": "1250", "end_time": "1400", "tags": {"title": "Credits"}},
        {"start_time": "1410", "end_time": "1410", "tags": {"title": "Chapter 18"}},
    ]
    assert await _analyze(1400, b"", chapters=chapters) == 1250


@pytest.mark.asyncio
async def test_single_episode_season_still_has_an_outro(db_session):
    season = MediaItem(guid=uuid4(), media_type=MediaType.SEASONS, title="Season")
    db_session.add(season)
    await db_session.flush()
    episode = MediaItem(
        guid=uuid4(),
        media_type=MediaType.EPISODES,
        parent_guid=season.guid,
        title="Episode",
        files=[MediaFile(file_path="/library/shows/episode.mkv", duration=1400)],
    )
    db_session.add(episode)
    await db_session.flush()
    with (
        patch(
            "streamarr.modules.music.services.chromaprint.ComputingService"
        ) as provider,
        patch(
            "streamarr.modules.music.services.chromaprint.MediaMarkerService"
        ) as markers,
    ):
        computing = provider.return_value.__aenter__.return_value
        computing.analyze.return_value = _blackdetect((240, 243))
        markers.return_value.create_marker = AsyncMock()
        result = await ChromaprintService(db_session).detect_intros_for_season(
            season.guid
        )
    assert result == {"outro": {"detected": 1}, "detected": 1}
    computing.analyze.assert_awaited_once_with(
        episode.files[0].file_path, "blackdetect", start=1100, duration=300
    )
    assert markers.return_value.create_marker.await_args.args[1].start_seconds == 1340
