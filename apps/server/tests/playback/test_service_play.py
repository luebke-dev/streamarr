"""Tests for play service – covers uncovered lines."""

import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.acquisition import tasks as acquisition_tasks
from streamarr.modules.computing.services.computing import ComputingService
from streamarr.modules.downloads.clients.base import PLAY_NOW
from streamarr.modules.playback.services.play import (
    _match_language,
    _probe_video_with_computing_service,
    _structure_probe_data,
    negotiate_codecs,
    prefetch_next_episode,
    resolve_play_action,
    select_streams_for_user,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_file(**overrides):
    defaults = {
        "codec": "h264",
        "width": 1920,
        "height": 1080,
        "file_path": "/library/movies/test.mkv",
        "file_size": 5000000,
        "duration": 7200,
    }
    defaults.update(overrides)
    f = MagicMock()
    for k, v in defaults.items():
        setattr(f, k, v)
    return f


# ---------------------------------------------------------------------------
# negotiate_codecs: audio-only path (line 108 – no source_video_codec)
# ---------------------------------------------------------------------------


class TestNegotiateCodecsAudioOnly:
    def test_audio_only_returns_none_video(self):
        """Audio-only file sets video_codec=None, resolution=None."""
        source_info = {"video_codec": None, "audio_codec": "aac"}
        file = _make_file(codec=None, width=0, height=0)

        result = negotiate_codecs(
            source_info=source_info,
            probe_data={"audio_streams": [{"codec_name": "aac"}]},
            file=file,
            supported_video_codecs=None,
            supported_audio_codecs="aac,opus",
            client_max_resolution=None,
        )

        assert result.video_codec is None
        assert result.resolution is None
        assert result.audio_codec in ("aac", "copy")

    def test_audio_only_aac_fallback(self):
        """Audio-only with unknown codec falls back to aac if client supports it."""
        source_info = {"video_codec": None, "audio_codec": "pcm_s16le"}
        file = _make_file(codec=None, width=0, height=0)

        result = negotiate_codecs(
            source_info=source_info,
            probe_data={"audio_streams": [{"codec_name": "pcm"}]},
            file=file,
            supported_video_codecs=None,
            supported_audio_codecs="aac,opus",
            client_max_resolution=None,
        )

        assert result.video_codec is None
        assert result.audio_codec == "aac"

    def test_audio_only_requested_fallback(self):
        """Audio-only with no aac support falls back to requested_audio_codec."""
        source_info = {"video_codec": None, "audio_codec": "pcm_s16le"}
        file = _make_file(codec=None, width=0, height=0)

        result = negotiate_codecs(
            source_info=source_info,
            probe_data={"audio_streams": [{"codec_name": "pcm"}]},
            file=file,
            supported_video_codecs=None,
            supported_audio_codecs="opus",  # no aac
            client_max_resolution=None,
            requested_audio_codec="mp3",
        )

        assert result.audio_codec == "mp3"


# ---------------------------------------------------------------------------
# negotiate_codecs: resolution downscale prevents copy (lines 247-250)
# ---------------------------------------------------------------------------


class TestNegotiateCodecsResolutionDownscale:
    def test_resolution_downscale_prevents_copy(self):
        """When source exceeds client max resolution, copy is not used."""
        source_info = {"video_codec": "h264", "audio_codec": "aac", "height": 2160}
        file = _make_file(height=2160)

        result = negotiate_codecs(
            source_info=source_info,
            probe_data={"video_streams": [{"codec_name": "h264"}]},
            file=file,
            supported_video_codecs="h264,h265",
            supported_audio_codecs="aac",
            client_max_resolution="1080p",
        )

        assert result.video_codec != "copy"
        assert result.resolution == "1920x1080"


# ---------------------------------------------------------------------------
# negotiate_codecs: codec priority fallback (lines 271-278)
# ---------------------------------------------------------------------------


class TestNegotiateCodecsFallback:
    def test_unsupported_source_codec_triggers_priority_fallback(self):
        """When source codec isn't supported, first priority match is used."""
        source_info = {"video_codec": "mpeg2", "audio_codec": "aac", "height": 1080}
        file = _make_file()

        result = negotiate_codecs(
            source_info=source_info,
            probe_data={"video_streams": [{"codec_name": "mpeg2"}]},
            file=file,
            supported_video_codecs="h264",
            supported_audio_codecs="aac",
            client_max_resolution=None,
        )

        assert result.video_codec == "h264"

    def test_no_matching_codec_falls_back_to_h264(self):
        """When no priority codec matches client, fallback to h264."""
        source_info = {"video_codec": "mpeg2", "audio_codec": "aac", "height": 1080}
        file = _make_file()

        result = negotiate_codecs(
            source_info=source_info,
            probe_data={"video_streams": [{"codec_name": "mpeg2"}]},
            file=file,
            supported_video_codecs="theora",  # not in priority list
            supported_audio_codecs="aac",
            client_max_resolution=None,
        )

        # Falls through all codecs, h264 is the fallback
        assert result.video_codec == "h264"


# ---------------------------------------------------------------------------
# negotiate_codecs: resolution limit without copy (lines 297-302)
# ---------------------------------------------------------------------------


class TestNegotiateCodecsResolutionLimit:
    def test_resolution_limit_applied_when_not_copy(self):
        """client_max_resolution applies when codec is not copy."""
        source_info = {"video_codec": "mpeg2", "audio_codec": "aac"}
        file = _make_file()

        result = negotiate_codecs(
            source_info=source_info,
            probe_data={"video_streams": [{"codec_name": "mpeg2"}]},
            file=file,
            supported_video_codecs="h264",
            supported_audio_codecs="aac",
            client_max_resolution="720p",
        )

        assert result.resolution == "1280x720"

    def test_resolution_limit_4k_returns_none(self):
        """client_max_resolution='4k' returns None (no downscale)."""
        source_info = {"video_codec": "mpeg2", "audio_codec": "aac"}
        file = _make_file()

        result = negotiate_codecs(
            source_info=source_info,
            probe_data={"video_streams": [{"codec_name": "mpeg2"}]},
            file=file,
            supported_video_codecs="h264",
            supported_audio_codecs="aac",
            client_max_resolution="4k",
        )

        assert result.resolution is None


# ---------------------------------------------------------------------------
# negotiate_codecs: audio codec copy path (lines 310-315)
# ---------------------------------------------------------------------------


class TestNegotiateCodecsAudioCopy:
    def test_audio_copy_for_supported_passthrough(self):
        """Copy is used for passthrough-eligible audio codecs."""
        source_info = {"video_codec": "h264", "audio_codec": "aac", "height": 1080}
        file = _make_file()

        result = negotiate_codecs(
            source_info=source_info,
            probe_data={"video_streams": [{"codec_name": "h264"}], "audio_streams": [{"codec_name": "aac"}]},
            file=file,
            supported_video_codecs="h264",
            supported_audio_codecs="aac",
            client_max_resolution=None,
        )

        assert result.audio_codec == "copy"

    def test_audio_transcode_for_lossy_surround(self):
        """Surround codecs (ac3, dts) are transcoded, not copied."""
        source_info = {"video_codec": "h264", "audio_codec": "ac3", "height": 1080}
        file = _make_file()

        result = negotiate_codecs(
            source_info=source_info,
            probe_data={"video_streams": [{"codec_name": "h264"}], "audio_streams": [{"codec_name": "ac3"}]},
            file=file,
            supported_video_codecs="h264",
            supported_audio_codecs="aac",
            client_max_resolution=None,
        )

        assert result.audio_codec == "aac"


# ---------------------------------------------------------------------------
# resolve_play_action (lines 345-464)
# ---------------------------------------------------------------------------


class TestResolvePlayAction:
    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("state", "progress", "expected"),
        [("Completed", 100.0, "importing"), ("Downloading", 45.5, "Downloading")],
    )
    async def test_existing_download(self, db_session: AsyncSession, state, progress, expected):
        download = MagicMock(status=state, progress=progress)
        with (
            patch("streamarr.modules.playback.services.play.local_source", return_value=None),
            patch("streamarr.modules.playback.services.play.current_download", return_value=download),
            patch.object(acquisition_tasks.auto_download_media_item, "kiq", AsyncMock()) as enqueue,
            patch.object(acquisition_tasks.search_media_item_releases, "kiq", AsyncMock()) as search,
        ):
            result = await resolve_play_action(db_session, MagicMock(title="Test Movie"), uuid.uuid4())

        assert result.status == "downloading"
        assert result.download_progress == progress
        assert result.download_status == expected
        enqueue.assert_not_awaited()
        search.assert_not_awaited()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("flags", [(True, True), (True, False), (False, False)])
    async def test_release_dispatch(self, db_session: AsyncSession, flags, test_user):
        media_id = uuid.uuid4()
        user_id = test_user.guid
        with (
            patch(
                "streamarr.modules.playback.services.play.local_source",
                return_value=None,
            ),
            patch(
                "streamarr.modules.playback.services.play.current_download",
                return_value=None,
            ),
            patch(
                "streamarr.modules.playback.services.play.release_flags",
                return_value=flags,
            ),
            patch(
                "streamarr.modules.acquisition.services.auto_download.AutoDownloadService.plan_download",
                return_value=MagicMock(),
            ) as plan,
            patch(
                "streamarr.modules.acquisition.services.auto_download.AutoDownloadService.queue_plan",
                new_callable=AsyncMock,
            ) as claim,
            patch.object(
                acquisition_tasks.search_media_item_releases, "kiq", AsyncMock()
            ) as search,
        ):
            result = await resolve_play_action(db_session, MagicMock(title="Test Movie"), media_id, user_guid=user_id)

        if flags[1]:
            assert result.status == "downloading"
            assert result.download_phase == "queued"
            plan.assert_awaited_once_with(
                str(media_id), user_guid=str(user_id), platform=None, priority=PLAY_NOW
            )
            claim.assert_awaited_once_with(
                plan.return_value, str(user_id), priority=PLAY_NOW
            )
            search.assert_not_awaited()
        else:
            assert result.status == "searching"
            search.assert_awaited_once()
            assert search.await_args.args == (str(media_id), str(user_id))
            claim.assert_not_awaited()


# ---------------------------------------------------------------------------
# _probe_video_with_computing_service (lines 580-594, 597-598, 610-619)
# ---------------------------------------------------------------------------


class TestProbeVideoWithComputingService:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("reason", [TimeoutError, RuntimeError, None])
    async def test_unavailable_probe(self, reason):
        with patch.object(
            ComputingService, "probe_media_file", side_effect=reason, return_value=None
        ) as probe:
            assert (
                await _probe_video_with_computing_service("/library/test.mkv", object())
                is None
            )
            probe.assert_awaited_once_with("/library/test.mkv")

    @pytest.mark.asyncio
    async def test_remote_probe_structured_like_a_library_scan(self):
        result = {
            "streams": [
                {"codec_type": kind, "index": idx, "codec_name": name}
                for idx, (kind, name) in enumerate(
                    [("video", "hevc"), ("audio", "aac"), ("subtitle", "ass")]
                )
            ],
            "format": {"duration": "90"},
        }
        with patch.object(ComputingService, "probe_media_file", return_value=result):
            data = await _probe_video_with_computing_service(
                "/library/test.mkv", object()
            )
        assert data["format"]["duration"] == "90"
        for stream in result["streams"]:
            assert (
                data[stream["codec_type"] + "_streams"][0]["codec_name"]
                == stream["codec_name"]
            )


class TestStructureProbeData:
    def test_structure_probe_data_delegates(self):
        """_structure_probe_data delegates to plugins.base.structure_probe_data."""
        mock_structured = {
            "video_streams": [{"codec_name": "h264"}],
            "audio_streams": [{"codec_name": "aac"}],
            "subtitle_streams": [],
        }

        with patch("streamarr.modules.libraries.types.base.structure_probe_data", return_value=mock_structured):
            result = _structure_probe_data({"streams": []}, "/test.mkv")

        assert result["video_streams"] == [{"codec_name": "h264"}]


# ---------------------------------------------------------------------------
# _match_language: reverse mapping (line 884)
# ---------------------------------------------------------------------------


class TestMatchLanguage:
    def test_reverse_mapping_stream_iso1_preferred_iso2(self):
        """stream_lang=iso1, preferred=iso2 matches via reverse lookup."""
        assert _match_language("de", "ger") is True
        assert _match_language("de", "deu") is True
        assert _match_language("en", "eng") is True

    def test_no_match_returns_false(self):
        """Unrelated languages return False."""
        assert _match_language("de", "jpn") is False

    def test_empty_inputs_return_false(self):
        assert _match_language("", "en") is False
        assert _match_language("en", "") is False


# ---------------------------------------------------------------------------
# prefetch_next_episode (lines 345-464 in the function)
# ---------------------------------------------------------------------------


class TestPrefetchNextEpisode:
    @pytest.mark.asyncio
    async def test_prefetch_not_episode_returns_early(self, db_session: AsyncSession):
        """If current item is not SHOWS type, returns early."""
        mock_svc = MagicMock()
        mock_svc.get_by_id = AsyncMock(return_value=None)

        with patch("streamarr.modules.media.services.media.MediaService", return_value=mock_svc):
            # Should not raise
            await prefetch_next_episode(db_session, uuid.uuid4())

    @pytest.mark.asyncio
    async def test_prefetch_exception_caught(self, db_session: AsyncSession):
        """Exceptions in prefetch are caught and logged."""
        mock_svc = MagicMock()
        mock_svc.get_by_id = AsyncMock(side_effect=Exception("db error"))

        with patch("streamarr.modules.media.services.media.MediaService", return_value=mock_svc):
            # Should not raise
            await prefetch_next_episode(db_session, uuid.uuid4())


# ---------------------------------------------------------------------------
# select_streams_for_user (covers select logic)
# ---------------------------------------------------------------------------


class TestSelectStreamsForUser:
    def test_select_default_audio_stream(self):
        """When no preferred language, uses default stream."""
        probe_data = {
            "audio_streams": [
                {"language": "eng", "default": False},
                {"language": "ger", "default": True},
            ],
            "subtitle_streams": [],
        }

        result = select_streams_for_user(probe_data, preferred_audio_languages=["fr"])
        # No match for French, should fall back to default (index 1)
        assert result["audio_stream"] == 1

    def test_select_matched_audio_stream(self):
        """Preferred language matches an audio stream."""
        probe_data = {
            "audio_streams": [
                {"language": "eng", "default": True},
                {"language": "ger", "default": False},
            ],
            "subtitle_streams": [],
        }

        result = select_streams_for_user(probe_data, preferred_audio_languages=["de"])
        assert result["audio_stream"] == 1

    def test_select_subtitle_stream(self):
        """Subtitle stream is selected by language preference."""
        probe_data = {
            "audio_streams": [{"language": "eng", "default": True}],
            "subtitle_streams": [
                {"language": "eng", "forced": False},
                {"language": "ger", "forced": False},
            ],
        }

        result = select_streams_for_user(
            probe_data,
            preferred_audio_languages=["en"],
            preferred_subtitle_language="de",
        )
        assert result["subtitle_stream"] == 1

    def test_empty_probe_data_returns_defaults(self):
        """Empty probe data returns default indices."""
        result = select_streams_for_user({})
        assert result["audio_stream"] == 0
        assert result["subtitle_stream"] is None

    def test_none_probe_data_returns_defaults(self):
        """None probe data returns default indices."""
        result = select_streams_for_user(None)
        assert result["audio_stream"] == 0
        assert result["subtitle_stream"] is None


@pytest.mark.asyncio
async def test_release_flags_are_scoped_to_the_requested_item(db_session):
    from datetime import UTC, datetime

    from streamarr.modules.media.models.media import (
        MediaItem,
        MediaRelease,
        MediaReleaseLink,
        MediaType,
    )
    from streamarr.modules.playback.queries import release_flags

    item = MediaItem(guid=uuid.uuid4(), title="Movie", media_type=MediaType.MOVIES)
    release = MediaRelease(
        guid=uuid.uuid4(), title="Movie.1080p", media_item_guid=item.guid,
        publish_date=datetime.now(UTC),
    )
    db_session.add_all([item, release])
    await db_session.flush()
    assert await release_flags(db_session, item.guid) == (True, False)
    db_session.add(MediaReleaseLink(media_release_guid=release.guid, link="test", link_type="torrent"))
    await db_session.flush()
    assert await release_flags(db_session, item.guid) == (True, True)
    assert await release_flags(db_session, uuid.uuid4()) == (False, False)


@pytest.fixture
async def playback_probe_queue():
    from fakeredis.aioredis import FakeRedis

    from streamarr.modules.media import tasks
    from streamarr.modules.media.services import probing

    async with FakeRedis(decode_responses=True) as redis:
        with (
            patch.object(probing, "get_redis", return_value=redis),
            patch.object(tasks.probe_media_file, "kiq", new_callable=AsyncMock) as probe,
        ):
            yield probe


@pytest.mark.asyncio
@pytest.mark.parametrize("raw", ["[1]", '"text"', "invalid", "null"])
async def test_invalid_probe_queues_refresh(raw, playback_probe_queue):
    from streamarr.modules.media import tasks
    from streamarr.modules.playback.services.play import _local_play_action

    source = MagicMock(probe_data=raw, guid=uuid.uuid4())
    guid = str(source.guid)
    action = await _local_play_action(source)
    assert action.download_phase == "probing"
    assert action.download_progress is None
    assert (await _local_play_action(source)).download_phase == "probing"
    with patch.object(tasks, "_probe_media_file", return_value={"success": False}):
        await tasks.probe_media_file(guid)
    failed = await _local_play_action(source)
    assert failed.status == "error"
    assert failed.download_phase == "probe_failed"
    playback_probe_queue.assert_awaited_once_with(guid)
    # A rescan repairing the metadata should make the same file immediately playable.
    source.probe_data = '{"video_streams":[{"codec_name":"vp9"}]}'
    assert (await _local_play_action(source)).status == "ready"


@pytest.mark.asyncio
async def test_playback_probe_enqueue_failure_and_worker_timeout(playback_probe_queue):
    from streamarr.modules.media.services import probing

    guid = str(uuid.uuid4())
    playback_probe_queue.side_effect = [OSError, None]
    with pytest.raises(OSError):
        await probing.request_playback_probe(guid)
    assert await probing.request_playback_probe(guid)
    with patch.object(probing, "time") as clock:
        clock.time.return_value = 10**10
        assert not await probing.request_playback_probe(guid)
    assert playback_probe_queue.await_count == 2


def test_language_order_and_subtitle_fallback():
    data = {
        "audio_streams": [{"language": "eng"}, {"language": "ger", "default": True}],
        "subtitle_streams": [
            {"language": "deu", "forced": True},
            {"language": "deu", "forced": True},
        ],
    }
    assert select_streams_for_user(data, ["de", "en"], "de") == {
        "audio_stream": 1, "subtitle_stream": 0,
    }
    data["subtitle_streams"].append({"language": "ger"})
    assert select_streams_for_user(data, None, "de") == {
        "audio_stream": 0, "subtitle_stream": 2,
    }


@pytest.mark.asyncio
async def test_local_book_skips_media_probe_and_download():
    from streamarr.modules.media.models.media import MediaType
    from streamarr.modules.playback.services import play

    item = MagicMock(media_type=MediaType.BOOKS)
    source = _make_file(file_path="/library/books/example.epub", probe_data=None)
    with (
        patch.object(play, "local_source", return_value=source),
        patch.object(play, "current_download") as download,
        patch.object(play, "parse_probe_data") as probe,
    ):
        action = await play.resolve_play_action(AsyncMock(), item, uuid.uuid4())
    assert action.status == "ready"
    assert action.file_path == source.file_path
    probe.assert_not_called()
    download.assert_not_called()
