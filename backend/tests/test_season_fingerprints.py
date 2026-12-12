import random
from unittest.mock import AsyncMock

import pytest

from streamarr.services.chromaprint import ChromaprintService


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
