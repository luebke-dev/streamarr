"""Media inspection in Compose without Docker socket access."""

import asyncio
import os
import shutil
import wave
from unittest.mock import AsyncMock, MagicMock

import pytest

from streamarr.core import environment
from streamarr.modules.computing.services import computing, media_probe


@pytest.mark.parametrize(
    "compose,socket,remote,provider,expected",
    [
        ("1", False, "", "docker", True),
        ("1", True, "", "docker", False),
        ("1", False, "unix:///custom/runtime", "docker", False),
        ("1", False, "", "kubernetes", False),
        ("", False, "", "docker", False),
    ],
)
def test_direct_play_environment(
    monkeypatch, compose, socket, remote, provider, expected
):
    monkeypatch.setenv("STREAMARR_COMPOSE", compose)
    monkeypatch.setenv("DOCKER_HOST", remote)
    monkeypatch.setattr(environment, "docker_socket_available", lambda: socket)
    monkeypatch.setattr(environment, "get_computing_provider_domain", lambda: provider)
    assert environment.direct_play_only() is expected


async def test_base_compose_does_not_launch_a_sibling_container(monkeypatch):
    metadata = {"streams": [{"codec_type": "audio"}]}
    probe = AsyncMock(return_value=metadata)
    monkeypatch.setattr(computing, "direct_play_only", lambda: True)
    monkeypatch.setattr(computing, "probe_local_file", probe)
    async with computing.ComputingService(MagicMock()) as service:
        assert await service.probe_media_file("/library/a.webm") == metadata
        assert service._provider is None
    probe.assert_awaited_once_with("/library/a.webm", 30)


async def test_probe_rejects_non_files_before_launching_ffprobe(tmp_path, monkeypatch):
    launch = AsyncMock()
    monkeypatch.setattr(asyncio, "create_subprocess_exec", launch)
    fifo = tmp_path / "input"
    os.mkfifo(fifo)
    for path in [tmp_path, fifo, tmp_path / "missing", "https://example.invalid/video"]:
        assert await media_probe.probe_local_file(str(path)) is None
    launch.assert_not_awaited()


@pytest.mark.parametrize(
    "case", ["timeout", "oversize", "bad-json", "empty", "error", "cancel"]
)
async def test_probe_cleans_up_on_invalid_output_or_interruption(
    tmp_path, monkeypatch, case
):
    path = tmp_path / "sample"
    path.touch()
    proc = MagicMock(
        stdout=asyncio.StreamReader(), returncode=None, communicate=AsyncMock()
    )
    proc.wait = AsyncMock(return_value=int(case == "error"))
    monkeypatch.setattr(media_probe, "_MAX_OUTPUT", 64)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", AsyncMock(return_value=proc))
    if case in {"timeout", "cancel"}:
        if case == "cancel":
            proc.stdout.readexactly = AsyncMock(side_effect=asyncio.CancelledError)
            with pytest.raises(asyncio.CancelledError):
                await media_probe.probe_local_file(str(path))
        else:
            assert await media_probe.probe_local_file(str(path), 0) is None
    else:
        proc.stdout.feed_data(
            {
                "oversize": b" " * 65,
                "bad-json": b"not-json",
                "empty": b'{"streams":[]}',
                "error": b'{"streams":[{}]}',
            }[case]
        )
        proc.stdout.feed_eof()
        if case != "oversize":
            proc.returncode = proc.wait.return_value
        assert await media_probe.probe_local_file(str(path)) is None
    if proc.returncode is None:
        proc.kill.assert_called_once()
        proc.communicate.assert_awaited_once()
    else:
        proc.kill.assert_not_called()


@pytest.mark.skipif(
    not shutil.which("ffprobe"), reason="ffprobe is included in the Compose image"
)
async def test_probe_reads_audio_and_does_not_follow_playlists(tmp_path):
    path = tmp_path / "sound file.wav"
    with wave.open(str(path), "wb") as track:
        track.setnchannels(1)
        track.setsampwidth(2)
        track.setframerate(8000)
        track.writeframes(bytes(16000))
    info = await media_probe.probe_local_file(str(path))
    assert info["streams"][0]["codec_type"] == "audio"
    assert float(info["format"]["duration"]) == pytest.approx(1)
    assert info["format"]["filename"] == str(path)
    playlist = tmp_path / "playlist.ffconcat"
    playlist.write_text("ffconcat version 1.0\nfile 'sound file.wav'\n")
    assert await media_probe.probe_local_file(str(playlist)) is None
