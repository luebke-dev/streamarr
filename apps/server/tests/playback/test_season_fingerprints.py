import random
from unittest.mock import AsyncMock

import pytest

from streamarr.modules.music.services.chromaprint import ChromaprintService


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


@pytest.mark.asyncio
async def test_extract_full_prefix_and_cleanup():
    provider = AsyncMock()
    provider.start_task.return_value = "task"
    provider.get_task_status.return_value = "completed"
    provider.get_task_logs.return_value = "DURATION=600\nFINGERPRINT=123,456\n"
    path = "/library/shows/a b's.mkv"
    service = ChromaprintService(AsyncMock())
    assert (
        await service._extract_fingerprint(provider, path, 600) == "FINGERPRINT=123,456"
    )
    assert provider.start_task.call_args.kwargs["command"] == [
        "fpcalc",
        "-length",
        "600",
        "-raw",
        path,
    ]
    provider.delete_task.assert_awaited_once_with("task")


def test_outro_uses_end_card_cluster_not_last_second():
    events = [(150, 151, 1), (261, 269, 8), (271, 273, 2), (275, 278, 3), (299, 300, 1)]
    assert ChromaprintService._outro_transition(events, 2350, 2650) == 2611
    assert ChromaprintService._outro_transition(events[-1:], 2350, 2650) is None


@pytest.mark.asyncio
async def test_episode_analysis_is_deduplicated_and_retries_failed_enqueue(monkeypatch):
    from uuid import uuid4

    from streamarr.modules.playback import tasks as worker
    from streamarr.modules.playback.services import session as playback

    redis = AsyncMock()
    redis.set.side_effect = [True, False, True]
    job = AsyncMock(side_effect=[None, RuntimeError("offline")])
    monkeypatch.setattr(playback, "_get_redis", AsyncMock(return_value=redis))
    monkeypatch.setattr(worker.detect_intro_outro_season, "kiq", job)
    season, episode = uuid4(), uuid4()
    await playback._enqueue_episode_analysis(season, episode)
    await playback._enqueue_episode_analysis(season, episode)
    job.assert_awaited_once_with(str(season), str(episode))
    with pytest.raises(RuntimeError):
        await playback._enqueue_episode_analysis(season, episode)
    redis.delete.assert_awaited_once_with(f"markers:on-demand:{episode}")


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
