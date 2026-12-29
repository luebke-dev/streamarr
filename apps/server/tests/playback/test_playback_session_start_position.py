from types import SimpleNamespace

import pytest

from streamarr.modules.playback.services.session import (
    _normalize_transcode_start_position,
)


def _media_file(duration):
    return SimpleNamespace(duration=duration)


def test_normalize_transcode_start_resets_positions_beyond_duration():
    assert _normalize_transcode_start_position(_media_file(3275.328), 3514) == 0


def test_normalize_transcode_start_clamps_positions_too_close_to_end():
    assert _normalize_transcode_start_position(_media_file(100), 95) == 90


def test_normalize_transcode_start_keeps_valid_resume_position():
    assert _normalize_transcode_start_position(_media_file(100), 45) == 45


def test_normalize_transcode_start_preserves_unknown_duration_positions():
    assert _normalize_transcode_start_position(_media_file(None), 45) == 45


@pytest.mark.asyncio
@pytest.mark.parametrize("dv_profile", [None, 5])
async def test_seek_preserves_initial_transcode_parameters(dv_profile):
    import json
    from unittest.mock import AsyncMock, patch
    from uuid import uuid4

    from streamarr.modules.playback.services.session import (
        PlaybackSessionService,
        StreamSelection,
    )

    service = PlaybackSessionService(db=object(), capability_resolver=None)
    probe = {"video_streams": [{"color_transfer": "smpte2084"}]}
    if dv_profile:
        probe = {"video_streams": [{"side_data_list": [{"dv_profile": dv_profile}]}]}
    codecs = {"video_codec": "h264", "audio_codec": "aac", "resolution": "1920x1080"}
    selection = StreamSelection(2, 1, True)
    media = {
        "current_user": SimpleNamespace(guid=uuid4(), preferred_username="Test"),
        "media_item": SimpleNamespace(title="Movie"),
        "media_id": uuid4(),
        "content_type": "movie",
        "file": SimpleNamespace(
            file_path="/movie.mkv",
            width=3840,
            height=2160,
            codec="hevc",
            probe_data=json.dumps(probe),
        ),
        "video_bitrate": "5M",
        "audio_bitrate": "128k",
    }
    decision = SimpleNamespace(
        probe_data=probe,
        codec_result=SimpleNamespace(**codecs),
        audio_only=False,
    )
    request = SimpleNamespace(**media, decision=decision, start_position=0)
    token = SimpleNamespace(token="test")
    with (
        patch(
            "streamarr.modules.playback.services.session.start_transcode_container",
            new_callable=AsyncMock,
        ) as launch,
        patch(
            "streamarr.modules.playback.services.session.get_play_token_service",
            return_value=AsyncMock(),
        ),
        patch.object(service, "_create_direct_play_token", return_value=token),
        patch.object(service, "_ensure_transcode_capacity"),
    ):
        await service._start_transcode_session(request, "initial", selection)
        _, session = await service._start_seek_session(
            **media,
            selection=selection,
            request=SimpleNamespace(**codecs, position=123),
        )
    initial, seek = [call.kwargs for call in launch.await_args_list]
    assert initial["hdr_source"] and initial["burn_subtitles"]
    assert initial["dolby_vision_profile"] == dv_profile
    assert initial["source_size"] == (3840, 2160)
    assert (initial["audio_stream_index"], initial["subtitle_stream_index"]) == (2, 1)
    assert seek == {
        **initial,
        "start_position": 123,
        "session_id": session,
    }


def test_client_budget_and_hevc_aliases():
    from streamarr.modules.playback.services.decision import (
        PlaybackDecisionError,
        capped_video_bitrate,
        is_direct_playable,
        negotiate_codecs,
    )

    assert capped_video_bitrate(4_000_000, "5M", "128k") == "3472k"
    assert capped_video_bitrate(4_000_000, "2M", "128k") == "2000k"
    assert capped_video_bitrate(None, None, "128k") is None
    with pytest.raises(PlaybackDecisionError):
        capped_video_bitrate(100_000, None, "128k")
    source = {"video_codec": "hevc", "audio_codec": "aac", "height": 1080}
    assert is_direct_playable(source, "hevc", "aac")
    options = {
        "source_info": source,
        "file": SimpleNamespace(codec="hevc", height=1080),
        "probe_data": source,
        "supported_video_codecs": "hevc",
        "supported_audio_codecs": "aac",
        "client_max_resolution": None,
    }
    assert negotiate_codecs(**options).video_codec == "copy"
    assert (
        negotiate_codecs(**options, requested_resolution="1280x720").video_codec
        == "h265"
    )


def test_resolution_limits_preserve_smaller_requests_and_map_admin_presets():
    from streamarr.modules.playback.services.decision import apply_quality_restrictions
    from streamarr.modules.transcoding.formats import capped_resolution, ffmpeg_size

    def effective(limit):
        return apply_quality_restrictions(
            max_video_quality="uhd",
            client_max_resolution="4k",
            transcoding_max_resolution=limit,
        ).client_max_resolution

    assert ffmpeg_size(effective("2160p")) == "3840x2160"
    assert ffmpeg_size(effective("1440p")) == "2560x1440"
    assert capped_resolution("1280x720", effective("1440p")) == "1280x720"
    assert capped_resolution("3840x2160", effective("1440p")) == "2560x1440"
