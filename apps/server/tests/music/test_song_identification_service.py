from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from fastapi import HTTPException

from streamarr.modules.computing.services.computing import ComputingService
from streamarr.modules.music.services.song_identification import (
    SongIdentificationService,
)


@pytest.mark.asyncio
@pytest.mark.parametrize("produced", [True, False])
async def test_extract_audio_uses_typed_runner_operation(monkeypatch, produced):
    service = SongIdentificationService(object())
    path = "/library/movies/a film.mkv"
    monkeypatch.setattr(
        service,
        "_media_file",
        AsyncMock(
            return_value=SimpleNamespace(
                duration=150,
                file_path=path,
            )
        ),
    )
    identify = AsyncMock(return_value={"title": "Artist"})
    monkeypatch.setattr(service, "_identify_tmp", identify)
    with (
        patch.object(ComputingService, "analyze", return_value=b"") as analyze,
        patch(
            "streamarr.modules.music.services.song_identification.os.path.isfile",
            return_value=produced,
        ),
        patch.object(service, "_remove_tmp"),
    ):
        if produced:
            assert (await service.identify_song(uuid4(), 17.5))[
                "status"
            ] == "identified"
        else:
            with pytest.raises(HTTPException, match="Audio extraction failed"):
                await service.identify_song(uuid4(), 17.5)
            identify.assert_not_awaited()
    sample_id = analyze.await_args.kwargs["id"]
    assert len(sample_id) == 32 and sample_id.isalnum()
    analyze.assert_awaited_once_with(
        path, "audio_sample", start=10, duration=15, id=sample_id, timeout_seconds=60
    )
    if produced:
        identify.assert_awaited_once_with(f"/temp/shazam_{sample_id}.wav")
