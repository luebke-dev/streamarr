import os
from unittest.mock import AsyncMock

import httpx
import pytest

from streamarr.infrastructure.storage.files import open_regular_file
from streamarr.modules.computing.services import media_probe as media
from streamarr.modules.computing.services import runners
from tests.computing.fixtures import node


def test_regular_file_guard_rejects_pipe_directory_and_untrusted_symlink(tmp_path):
    path = tmp_path / "input"
    path.write_bytes(b"file")
    link = tmp_path / "alias"
    link.symlink_to(path)
    fifo = tmp_path / "pipe"
    os.mkfifo(fifo)
    with open_regular_file(path) as f:
        assert f.read() == b"file"
    for other in (link, fifo, tmp_path):
        with pytest.raises((OSError, ValueError)):
            open_regular_file(other)


@pytest.mark.asyncio
async def test_probe_uses_one_typed_operation_and_replaces_fd_name(monkeypatch):
    path = "/library/movies/[test].mkv"
    result = httpx.Response(
        200, json={"format": {"filename": "fd:"}, "streams": [{"codec_type": "video"}]}
    )
    request = AsyncMock(return_value=(node(), result))
    monkeypatch.setattr(runners, "dispatch", request)
    info = await media.probe_local_file(path, timeout_seconds=300)
    assert info["format"]["filename"] == path
    request.assert_awaited_once_with(
        "analysis",
        "analyze",
        {"input_path": path, "operation": {"kind": "probe"}},
        timeout_seconds=32,
        db=None,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "output", [b"invalid", b"[]", b"{}", b'{"streams":[]}', b'{"streams":"oops"}']
)
async def test_bad_probe_results_are_not_stored(monkeypatch, output):
    monkeypatch.setattr(
        runners,
        "dispatch",
        AsyncMock(return_value=(node(), httpx.Response(200, content=output))),
    )
    assert await media.probe_local_file("/library/a.mp3") is None


@pytest.mark.asyncio
async def test_cover_extraction_and_missing_runner(monkeypatch):
    request = AsyncMock(
        side_effect=[
            (node(), httpx.Response(200, content=b"jpeg")),
            runners.Unavailable(),
        ]
    )
    monkeypatch.setattr(runners, "dispatch", request)
    assert not await media.extract_cover("/library/a.mp3", -1)
    request.assert_not_awaited()
    assert await media.extract_cover("/library/a.mp3", 2) == b"jpeg"
    assert request.await_args.args[2]["operation"] == {"kind": "cover", "index": 2}
    assert await media.probe_local_file("/library/a.mp3") is None
