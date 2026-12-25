import random
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from streamarr.modules.media.models.media import MediaFile, MediaItem, MediaType
from streamarr.modules.music.services.chromaprint import ChromaprintService
from streamarr.modules.playback.models.media_marker import MediaMarker


def test_local_timestamps_and_unmatched_episode():
    rng = random.Random(42)

    def noise(n):
        return [rng.getrandbits(32) for _ in range(n)]

    theme = noise(140)
    episodes = {
        str(i): "DURATION=600\nFINGERPRINT="
        + ",".join(map(str, noise(i * 500) + theme + noise(91)))
        for i in range(4)
    }
    episodes["special"] = "FINGERPRINT=" + ",".join(map(str, noise(500)))
    matches = ChromaprintService._find_common_segments(episodes)
    assert set(matches) == {"0", "1", "2", "3"}
    for i in range(4):
        [(start, end, confidence)] = matches[str(i)]
        assert start == pytest.approx(i * 500 * 1365 / 11025, abs=1)
        assert end - start == pytest.approx(17, abs=2)
        assert confidence == 0.75


def test_bad_cache_and_silence():
    silence = "FINGERPRINT=" + ",".join(["0"] * 500)
    assert not ChromaprintService._find_common_segments(
        {"a": silence, "b": silence, "c": "FINGERPRINT=oops", "d": ""}
    )


def test_an_intro_does_not_make_silence_elsewhere_a_match():
    rng = random.Random(2731)

    def noise(n):
        return [rng.getrandbits(32) for _ in range(n)]

    theme = noise(200)
    episodes = {
        str(i): "FINGERPRINT="
        + ",".join(map(str, noise(110 + 35 * i) + theme + noise(180) + [913] * 900))
        for i in range(3)
    }
    matches = ChromaprintService._find_common_segments(episodes)
    for i in range(3):
        [(start, end, _)] = matches[str(i)]
        assert start == pytest.approx((110 + 35 * i) * 1365 / 11025, abs=1)
        assert end - start == pytest.approx(25, abs=2)


@pytest.mark.asyncio
async def test_two_recurring_sections_store_one_supported_intro(monkeypatch):
    service = ChromaprintService(AsyncMock())
    target, peer = uuid4(), uuid4()
    markers = AsyncMock()
    monkeypatch.setattr(
        service, "_fingerprints", AsyncMock(return_value={target: "", peer: ""})
    )
    monkeypatch.setattr(
        service,
        "_find_common_segments",
        lambda _: {
            str(target): [(3, 18, 0.75), (50, 80, 1.0), (101, 140, 1.0)],
            str(peer): [(45, 75, 1.0)],
        },
    )
    result = await service._intro_markers([], target, markers)
    assert result == {"detected": 1, "segments": 1}
    markers.create_marker.assert_awaited_once()
    guid, marker = markers.create_marker.await_args.args
    assert guid == target
    assert (marker.marker_type, marker.source) == ("intro", "chromaprint")
    assert (marker.start_seconds, marker.end_seconds) == (50, 80)


@pytest.mark.parametrize("theme_length", [45, 240])
def test_still_audio_cannot_extend_a_match_or_turn_a_short_ident_into_an_intro(
    theme_length,
):
    rng = random.Random(434)
    theme = [rng.getrandbits(32) for _ in range(theme_length)]
    episodes = {
        str(i): "FINGERPRINT="
        + ",".join(map(str, [158] * (110 + i) + theme + [451] * 370))
        for i in range(3)
    }
    matches = ChromaprintService._find_common_segments(episodes)
    if theme_length == 45:
        assert not matches
        return
    step = 1365 / 11025
    for i in range(3):
        [(start, end, _)] = matches[str(i)]
        assert start == pytest.approx((110 + i) * step, abs=1)
        assert end - start == pytest.approx(theme_length * step, abs=1)


@pytest.mark.asyncio
async def test_extract_full_prefix_from_a_typed_analysis():
    provider = AsyncMock()
    provider.analyze.return_value = b"DURATION=600\nFINGERPRINT=123,456\n"
    path = "/library/shows/a b's.mkv"
    service = ChromaprintService(AsyncMock())
    assert (
        await service._extract_fingerprint(provider, path, 600) == "FINGERPRINT=123,456"
    )
    provider.analyze.assert_awaited_once_with(path, "fingerprint", duration=600)
    provider.analyze.return_value = b"FINGERPRINT=\n"
    assert await service._extract_fingerprint(provider, path, 600) is None


@pytest.mark.asyncio
async def test_episode_analysis_is_deduplicated_and_retries_failed_enqueue(monkeypatch):
    from streamarr.modules.playback import tasks as worker
    from streamarr.modules.playback.services import video_preparation as playback

    redis = AsyncMock()
    redis.set.side_effect = [True, False, True]
    job = AsyncMock(side_effect=[None, RuntimeError("offline")])
    monkeypatch.setattr(playback, "get_redis", AsyncMock(return_value=redis))
    monkeypatch.setattr(worker.detect_intro_outro_season, "kiq", job)
    season, episode = uuid4(), uuid4()
    await playback.enqueue_marker_analysis(episode, season_id=season)
    await playback.enqueue_marker_analysis(episode, season_id=season)
    job.assert_awaited_once_with(str(season), str(episode))
    with pytest.raises(RuntimeError):
        await playback.enqueue_marker_analysis(episode, season_id=season)
    redis.delete.assert_awaited_once_with(f"markers:on-demand:{episode}")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("kinds", "include_outros", "need_intro", "need_outro"),
    [
        ([], True, True, True),
        (["song", "ad"], True, True, True),
        (["intro"], True, False, True),
        (["outro"], True, True, False),
        (["credits"], True, True, False),
        (["intro", "outro"], True, False, False),
        (["intro", "credits"], True, False, False),
        ([], False, True, False),
    ],
)
async def test_episode_analysis_only_runs_missing_detectors(
    db_session, monkeypatch, kinds, include_outros, need_intro, need_outro
):
    season = MediaItem(guid=uuid4(), media_type=MediaType.SEASONS, title="Season")
    db_session.add(season)
    await db_session.flush()
    episodes = [
        MediaItem(
            guid=uuid4(),
            media_type=MediaType.EPISODES,
            title=f"Episode {number}",
            parent_guid=season.guid,
            sequence_number=number,
            files=[MediaFile(file_path=f"/library/{number}.mkv")],
        )
        for number in (1, 2)
    ]
    target = episodes[0].guid
    db_session.add_all(episodes)
    db_session.add_all(
        MediaMarker(
            media_item_guid=target, marker_type=kind, start_seconds=0, end_seconds=10
        )
        for kind in kinds
    )
    await db_session.flush()

    service = ChromaprintService(db_session)
    intro = AsyncMock(return_value=None)
    outro = AsyncMock(return_value=0)
    monkeypatch.setattr(service, "_intro_markers", intro)
    monkeypatch.setattr(service, "_outro_markers", outro)
    await service.detect_intros_for_season(
        season.guid, target=target, include_outros=include_outros
    )
    assert intro.await_count == int(need_intro)
    assert outro.await_count == int(need_outro)


def test_separate_intro_and_outro():
    rng = random.Random(123)

    def noise(n):
        return [rng.getrandbits(32) for _ in range(n)]

    intro, outro = noise(150), noise(130)
    episodes = {
        str(i): "FINGERPRINT=" + ",".join(map(str, intro + noise(170) + outro))
        for i in range(3)
    }
    matches = ChromaprintService._find_common_segments(episodes)
    step = 1365 / 11025
    for guid in episodes:
        first, last = matches[guid]
        assert first[:2] == pytest.approx((0, 150 * step), abs=1)
        assert last[:2] == pytest.approx((320 * step, 450 * step), abs=1)
