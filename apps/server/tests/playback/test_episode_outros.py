import json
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


async def _analyze(duration, output, *, chapters=None, extra_data=None):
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
    assert marker.end_seconds == pytest.approx(duration, abs=0.001)
    if computing.analyze.await_count:
        computing.analyze.assert_awaited_once_with(
            episode.files[0].file_path,
            "blackdetect",
            start=int(duration) - 300,
            duration=301 if duration % 1 else 300,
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
async def test_outro_uses_end_card_cluster_not_last_second():
    events = [(150, 151), (261, 269), (271, 273), (275, 278), (299, 300)]
    assert await _analyze(2650, _blackdetect(*events)) == 2611
    assert await _analyze(2650, _blackdetect(events[-1])) is None


@pytest.mark.asyncio
async def test_do_not_extend_movie_credits_across_a_scene():
    computing = AsyncMock()
    computing.analyze.return_value = _blackdetect((160, 164), (278, 282))
    assert await detect_outro(computing, "/movies/test.mkv", 1400) == 1378


@pytest.mark.asyncio
@pytest.mark.parametrize("title", ["End Credits", "Abspann", "Credits"])
async def test_named_final_credits_work_without_fades(title):
    chapter = {"start_seconds": 1281.75, "title": title}
    assert await _analyze(1400, b"", extra_data={"chapters": [chapter]}) == 1281.75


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
