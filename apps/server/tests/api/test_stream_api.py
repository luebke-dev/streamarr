"""Tests for the Stream API endpoints (/api/stream/*)."""

import shutil
import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from httpx import AsyncClient


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
pytestmark = pytest.mark.usefixtures("media_runner")


def _mock_token_service(session_id="test-session", file_path="/path/to/file.mp3", content_id="content-123"):
    """Build a mock play token service and play token."""
    mock_service = AsyncMock()
    mock_play_token = MagicMock()
    mock_play_token.session_id = session_id
    mock_play_token.file_path = file_path
    mock_play_token.content_id = content_id
    mock_service.get_token = AsyncMock(return_value=mock_play_token)
    mock_service.extend_ttl = AsyncMock()
    mock_service.delete_token = AsyncMock()
    return mock_service, mock_play_token


def _mock_session_input_path(input_path: str):
    """Patch the transcoding-session lookup to report one source file.

    The trickplay endpoints resolve the session to the file it plays, because
    the sprite cache is keyed by file rather than by session.
    """
    session = MagicMock()
    session.input_path = input_path
    service = MagicMock()
    service.get_session = AsyncMock(return_value=session)
    return patch(
        "streamarr.modules.playback.routes.stream.get_transcoding_session_service",
        return_value=service,
    )


def _mock_token_service_invalid():
    """Build a mock play token service that returns None (invalid token)."""
    mock_service = AsyncMock()
    mock_service.get_token = AsyncMock(return_value=None)
    return mock_service


# ===========================================================================
# GET /{session_id}/playlist.m3u8
# ===========================================================================
@pytest.fixture
def hls(tmp_path, monkeypatch):
    monkeypatch.setattr("streamarr.modules.transcoding.services.transcoding_session.HLS_ROOT", tmp_path)
    monkeypatch.setattr("streamarr.modules.playback.routes.stream._PLAYLIST_STARTUP_WAIT_SECONDS", 0)

    def publish(segments=0):
        manifest = "#EXTM3U\n#EXT-X-TARGETDURATION:6\n"
        for index in range(segments):
            file = f"test-session_{index:03d}.ts"
            (tmp_path / file).touch()
            manifest += f"#EXTINF:6,\n{file}\n"
        (tmp_path / "test-session.m3u8").write_text(manifest)
        (tmp_path / "unrelated-session_001.ts").touch()

    return publish


class TestGetPlaylist:
    @pytest.mark.parametrize(
        ("tags", "expected"),
        [
            ("#EXT-X-PLAYLIST-TYPE:EVENT\n", "#EXT-X-START:TIME-OFFSET=0"),
            ("#EXT-X-PLAYLIST-TYPE:EVENT\n#EXT-X-START:TIME-OFFSET=3\n", None),
            ("#EXT-X-PLAYLIST-TYPE:VOD\n", None),
            ("", None),
        ],
    )
    async def test_on_demand_start(self, client: AsyncClient, hls, tmp_path, tags, expected):
        hls(7)
        path = tmp_path / "test-session.m3u8"
        manifest = path.read_text().replace("#EXTM3U\n", "#EXTM3U\n" + tags)
        path.write_text(manifest)
        service, _ = _mock_token_service(session_id="test-session")
        with patch("streamarr.modules.playback.routes.stream.get_play_token_service", return_value=service):
            response = await client.get(
                "/api/stream/test-session/playlist.m3u8",
                headers={"Authorization": "Bearer valid-token"},
            )
        assert response.status_code == 200
        if expected:
            assert response.text.index(expected) < response.text.index("#EXTINF:")
            assert response.text.replace(expected + "\n", "") == manifest
        else:
            assert response.text == manifest
        assert path.read_text() == manifest

    async def test_no_token(self, client: AsyncClient):
        resp = await client.get("/api/stream/test-session/playlist.m3u8")
        assert resp.status_code == 401
        assert "No play token" in resp.json()["detail"]

    async def test_invalid_token(self, client: AsyncClient):
        mock_service = _mock_token_service_invalid()
        with patch("streamarr.modules.playback.routes.stream.get_play_token_service", return_value=mock_service):
            resp = await client.get("/api/stream/test-session/playlist.m3u8?token=bad-token")
        assert resp.status_code == 401
        assert "Invalid or expired" in resp.json()["detail"]

    async def test_session_mismatch(self, client: AsyncClient):
        mock_service, _ = _mock_token_service(session_id="different-session")
        with patch("streamarr.modules.playback.routes.stream.get_play_token_service", return_value=mock_service):
            resp = await client.get("/api/stream/test-session/playlist.m3u8?token=valid-token")
        assert resp.status_code == 403
        assert "does not match" in resp.json()["detail"]

    async def test_playlist_not_found(self, client: AsyncClient, hls):
        mock_service, _ = _mock_token_service(session_id="test-session")
        with (
            patch("streamarr.modules.playback.routes.stream.get_play_token_service", return_value=mock_service),
        ):
            resp = await client.get("/api/stream/test-session/playlist.m3u8?token=valid-token")
        assert resp.status_code == 404
        assert "Playlist not found" in resp.json()["detail"]

    async def test_success(self, client: AsyncClient, hls):
        hls(0)
        mock_service, _ = _mock_token_service(session_id="test-session")
        with (
            patch("streamarr.modules.playback.routes.stream.get_play_token_service", return_value=mock_service),
        ):
            resp = await client.get("/api/stream/test-session/playlist.m3u8?token=valid-token")
        assert resp.status_code == 200
        assert resp.headers["content-type"] == "application/vnd.apple.mpegurl"
        assert "#EXTM3U" in resp.text
        mock_service.extend_ttl.assert_called_once()

    async def test_token_from_header(self, client: AsyncClient, hls):
        hls(0)
        mock_service, _ = _mock_token_service(session_id="test-session")
        with (
            patch("streamarr.modules.playback.routes.stream.get_play_token_service", return_value=mock_service),
        ):
            resp = await client.get(
                "/api/stream/test-session/playlist.m3u8",
                headers={"Authorization": "Bearer valid-token"},
            )
        assert resp.status_code == 200


# ===========================================================================
# GET /{session_id}/status
# ===========================================================================
class TestGetStreamStatus:
    async def test_no_token(self, client: AsyncClient):
        resp = await client.get("/api/stream/test-session/status")
        assert resp.status_code == 401

    async def test_invalid_token(self, client: AsyncClient):
        mock_service = _mock_token_service_invalid()
        with patch("streamarr.modules.playback.routes.stream.get_play_token_service", return_value=mock_service):
            resp = await client.get("/api/stream/test-session/status?token=bad")
        assert resp.status_code == 401

    async def test_session_mismatch(self, client: AsyncClient):
        mock_service, _ = _mock_token_service(session_id="other")
        with patch("streamarr.modules.playback.routes.stream.get_play_token_service", return_value=mock_service):
            resp = await client.get("/api/stream/test-session/status?token=tok")
        assert resp.status_code == 403

    async def test_status_ready(self, client: AsyncClient, hls):
        hls(2)
        mock_service, _ = _mock_token_service(session_id="test-session")
        with (
            patch("streamarr.modules.playback.routes.stream.get_play_token_service", return_value=mock_service),
            patch("streamarr.modules.playback.routes.stream.ComputingService") as mock_cs,
        ):
            mock_ctx = AsyncMock()
            mock_ctx.get_tasks_by_label = AsyncMock(return_value=[])
            mock_cs.return_value.__aenter__ = AsyncMock(return_value=mock_ctx)
            mock_cs.return_value.__aexit__ = AsyncMock(return_value=False)

            resp = await client.get("/api/stream/test-session/status?token=tok")
        assert resp.status_code == 200
        data = resp.json()
        assert data["is_ready"] is True
        assert data["segment_count"] == 2
        assert data["status"] == "ready"

    async def test_status_only_contacts_job_owner(
        self, client: AsyncClient, hls, tmp_path
    ):
        hls(1)
        (tmp_path / "test-session_more_000.ts").touch()
        tokens, _ = _mock_token_service(session_id="test-session")
        sessions = AsyncMock()
        sessions.get_session.return_value = MagicMock(input_path=None)
        sessions.get_session_runtime_status.return_value = {
            "coordinator": {"status": "running"}
        }
        with (
            patch(
                "streamarr.modules.playback.routes.stream.get_play_token_service",
                return_value=tokens,
            ),
            patch(
                "streamarr.modules.playback.routes.stream.get_transcoding_session_service",
                return_value=sessions,
            ),
            patch(
                "streamarr.modules.playback.routes.stream.ComputingService"
            ) as cluster,
        ):
            resp = await client.get("/api/stream/test-session/status?token=tok")
        assert resp.status_code == 200
        assert resp.json()["is_transcoding"] is True
        assert resp.json()["segment_count"] == 1
        cluster.assert_not_called()

    async def test_status_not_ready(self, client: AsyncClient, hls):
        mock_service, _ = _mock_token_service(session_id="test-session")
        with (
            patch("streamarr.modules.playback.routes.stream.get_play_token_service", return_value=mock_service),
            patch("streamarr.modules.playback.routes.stream.ComputingService") as mock_cs,
        ):
            mock_ctx = AsyncMock()
            mock_ctx.get_tasks_by_label = AsyncMock(return_value=[])
            mock_cs.return_value.__aenter__ = AsyncMock(return_value=mock_ctx)
            mock_cs.return_value.__aexit__ = AsyncMock(return_value=False)

            resp = await client.get("/api/stream/test-session/status?token=tok")
        assert resp.status_code == 200
        data = resp.json()
        assert data["is_ready"] is False
        assert data["status"] == "initializing"

    async def test_status_transcoding(self, client: AsyncClient, hls):
        hls(1)
        mock_service, _ = _mock_token_service(session_id="test-session")
        with (
            patch("streamarr.modules.playback.routes.stream.get_play_token_service", return_value=mock_service),
            patch("streamarr.modules.playback.routes.stream.ComputingService") as mock_cs,
        ):
            mock_ctx = AsyncMock()
            mock_ctx.get_tasks_by_label = AsyncMock(
                return_value=[{"status": "running", "task_id": "abc"}]
            )
            mock_cs.return_value.__aenter__ = AsyncMock(return_value=mock_ctx)
            mock_cs.return_value.__aexit__ = AsyncMock(return_value=False)

            resp = await client.get("/api/stream/test-session/status?token=tok")
        assert resp.status_code == 200
        data = resp.json()
        assert data["is_transcoding"] is True
        assert data["status"] == "transcoding"

    async def test_status_computing_service_exception(self, client: AsyncClient, hls):
        hls(1)
        """When ComputingService raises, is_transcoding should be False."""
        mock_service, _ = _mock_token_service(session_id="test-session")
        with (
            patch("streamarr.modules.playback.routes.stream.get_play_token_service", return_value=mock_service),
            patch("streamarr.modules.playback.routes.stream.ComputingService") as mock_cs,
        ):
            mock_cs.return_value.__aenter__ = AsyncMock(side_effect=Exception("docker down"))
            mock_cs.return_value.__aexit__ = AsyncMock(return_value=False)

            resp = await client.get("/api/stream/test-session/status?token=tok")
        assert resp.status_code == 200
        data = resp.json()
        assert data["is_transcoding"] is False


# ===========================================================================
# GET /{session_id}/trickplay
# ===========================================================================
class TestGetTrickplayManifest:
    async def test_direct_previews_use_only_the_file_bound_to_the_token(self, client, tmp_path):
        service, play = _mock_token_service(session_id=None, file_path="/library/movie.mkv")
        (tmp_path / "sprite_001.webp").write_bytes(b"frame")
        (tmp_path / ".complete").touch()
        with (
            patch("streamarr.modules.playback.routes.stream.get_play_token_service", return_value=service),
            patch("streamarr.modules.playback.routes.stream._resolve_media_file"),
            patch("streamarr.modules.playback.routes.stream.trickplay.cache_dir", return_value=tmp_path) as cache,
        ):
            url = "/api/stream/direct/trickplay?token=tok"
            data = (await client.get(url)).json()
            assert data["complete"] is True
            cache.assert_called_once_with("/library/movie.mkv")
            sprite = data["sprites"][0]["url"]
            assert (await client.get(sprite)).content == b"frame"
            play.session_id = "another-session"
            assert (await client.get(url)).status_code == 403
            assert (await client.get(sprite)).status_code == 403

    async def test_no_token(self, client: AsyncClient):
        resp = await client.get("/api/stream/test-session/trickplay")
        assert resp.status_code == 401

    async def test_lists_generated_sprites(self, client: AsyncClient, tmp_path):
        session_id = f"test-{uuid.uuid4().hex}"
        # Sprites are cached per source file; the session only says which file.
        trickplay_dir = tmp_path / "cache"
        trickplay_dir.mkdir(parents=True, exist_ok=True)
        try:
            (trickplay_dir / "sprite_001.webp").write_bytes(b"second")
            (trickplay_dir / "sprite_000.webp").write_bytes(b"first")
            (trickplay_dir / "bad.webp").write_bytes(b"ignored")

            mock_service, _ = _mock_token_service(session_id=session_id)
            with (
                patch(
                    "streamarr.modules.playback.routes.stream.get_play_token_service",
                    return_value=mock_service,
                ),
                _mock_session_input_path("/library/movies/x.mkv"),
                patch(
                    "streamarr.modules.playback.routes.stream.trickplay.cache_dir",
                    return_value=trickplay_dir,
                ),
            ):
                resp = await client.get(
                    f"/api/stream/{session_id}/trickplay?token=tok"
                )

            assert resp.status_code == 200
            data = resp.json()
            assert data["ready"] is True
            assert data["sprite_count"] == 2
            assert data["columns"] == 10
            assert data["rows"] == 10
            assert [sprite["file_name"] for sprite in data["sprites"]] == [
                "sprite_000.webp",
                "sprite_001.webp",
            ]
            assert data["sprites"][0]["start_seconds"] == 0
            assert data["sprites"][0]["end_seconds"] == 1000
            assert data["sprites"][1]["start_seconds"] == 1000
            assert data["sprites"][0]["url"].endswith(
                "/trickplay/sprite_000.webp?token=tok"
            )
        finally:
            shutil.rmtree(trickplay_dir, ignore_errors=True)

    async def test_no_sprites(self, client: AsyncClient, tmp_path):
        session_id = f"test-{uuid.uuid4().hex}"
        mock_service, _ = _mock_token_service(session_id=session_id)
        with (
            patch(
                "streamarr.modules.playback.routes.stream.get_play_token_service",
                return_value=mock_service,
            ),
            _mock_session_input_path("/library/movies/x.mkv"),
            patch(
                "streamarr.modules.playback.routes.stream.trickplay.cache_dir",
                return_value=tmp_path / "missing",
            ),
        ):
            resp = await client.get(f"/api/stream/{session_id}/trickplay?token=tok")

        assert resp.status_code == 200
        assert resp.json()["ready"] is False
        assert resp.json()["sprites"] == []


# ===========================================================================
# GET /{session_id}/check-position
# ===========================================================================
class TestCheckPosition:
    async def test_no_token(self, client: AsyncClient):
        resp = await client.get(
            "/api/stream/test-session/check-position?position=60&start_position=0"
        )
        assert resp.status_code == 401

    async def test_before_start(self, client: AsyncClient):
        mock_service, _ = _mock_token_service(session_id="test-session")
        with patch("streamarr.modules.playback.routes.stream.get_play_token_service", return_value=mock_service):
            resp = await client.get(
                "/api/stream/test-session/check-position?token=tok&position=5&start_position=10"
            )
        assert resp.status_code == 200
        data = resp.json()
        assert data["available"] is False
        assert data["reason"] == "before_start"

    async def test_available_segment(self, client: AsyncClient, hls):
        hls(3)
        mock_service, _ = _mock_token_service(session_id="test-session")
        with patch(
            "streamarr.modules.playback.routes.stream.get_play_token_service",
            return_value=mock_service,
        ):
            resp = await client.get(
                "/api/stream/test-session/check-position?token=tok&position=12&start_position=0&segment_duration=6"
            )
        assert resp.status_code == 200
        data = resp.json()
        assert data["available"] is True
        assert data["segment_index"] == 2

    async def test_not_transcoded_no_db(self, client: AsyncClient, hls):
        mock_service, _ = _mock_token_service(session_id="test-session")
        with patch(
            "streamarr.modules.playback.routes.stream.get_play_token_service",
            return_value=mock_service,
        ):
            resp = await client.get(
                "/api/stream/test-session/check-position?token=tok&position=60&start_position=0"
            )
        assert resp.status_code == 200
        data = resp.json()
        assert data["available"] is False
        assert data["reason"] == "not_transcoded"

    async def test_not_transcoded_transcoding_running(self, client: AsyncClient, hls):
        mock_service, _ = _mock_token_service(session_id="test-session")
        with (
            patch("streamarr.modules.playback.routes.stream.get_play_token_service", return_value=mock_service),
            patch("streamarr.modules.playback.routes.stream.ComputingService") as mock_cs,
        ):

            mock_ctx = AsyncMock()
            mock_ctx.get_tasks_by_label = AsyncMock(
                return_value=[{"status": "running", "task_id": "t1"}]
            )
            mock_cs.return_value.__aenter__ = AsyncMock(return_value=mock_ctx)
            mock_cs.return_value.__aexit__ = AsyncMock(return_value=False)

            # Need to pass db to trigger the db-based code path.
            # Since the endpoint has db: DatabaseSession = None, the route
            # will get a db session from the dependency override (not None).
            resp = await client.get(
                "/api/stream/test-session/check-position?token=tok&position=60&start_position=0"
            )
        assert resp.status_code == 200
        data = resp.json()
        assert data["available"] is False
        assert data["reason"] == "not_transcoded"


# ===========================================================================
# GET /file
# ===========================================================================
class TestStreamDirectFile:
    async def test_no_token(self, client: AsyncClient):
        resp = await client.get("/api/stream/file")
        assert resp.status_code == 401

    async def test_invalid_token(self, client: AsyncClient):
        mock_service = _mock_token_service_invalid()
        with patch("streamarr.modules.playback.routes.stream.get_play_token_service", return_value=mock_service):
            resp = await client.get("/api/stream/file?token=bad")
        assert resp.status_code == 401

    async def test_success_mp4(self, client: AsyncClient, tmp_path):
        video_file = tmp_path / "test.mp4"
        video_file.write_bytes(b"\x00" * 100)

        mock_service, _ = _mock_token_service(file_path=str(video_file))
        with (
            patch("streamarr.modules.playback.routes.stream.get_play_token_service", return_value=mock_service),
            patch("streamarr.modules.playback.routes.stream._ALLOWED_MEDIA_ROOTS", (tmp_path,)),
        ):
            resp = await client.get("/api/stream/file?token=tok")
        assert resp.status_code == 200
        assert "video/mp4" in resp.headers.get("content-type", "")
        assert resp.headers["accept-ranges"] == "bytes"
        mock_service.extend_ttl.assert_called_once()


# ===========================================================================
# GET /audio/file
# ===========================================================================
class TestStreamAudioFile:
    async def test_no_token(self, client: AsyncClient):
        resp = await client.get("/api/stream/audio/file")
        assert resp.status_code == 401

    async def test_invalid_token(self, client: AsyncClient):
        mock_service = _mock_token_service_invalid()
        with patch("streamarr.modules.playback.routes.stream.get_play_token_service", return_value=mock_service):
            resp = await client.get("/api/stream/audio/file?token=bad")
        assert resp.status_code == 401

    async def test_no_file_path(self, client: AsyncClient):
        mock_service, mock_token = _mock_token_service()
        mock_token.file_path = None
        with patch("streamarr.modules.playback.routes.stream.get_play_token_service", return_value=mock_service):
            resp = await client.get("/api/stream/audio/file?token=tok")
        assert resp.status_code == 404
        assert "No file path" in resp.json()["detail"]

    async def test_file_not_found(self, client: AsyncClient, tmp_path):
        missing_file = tmp_path / "missing.mp3"
        mock_service, mock_token = _mock_token_service(file_path=str(missing_file))
        with (
            patch("streamarr.modules.playback.routes.stream.get_play_token_service", return_value=mock_service),
            patch("streamarr.modules.playback.routes.stream._ALLOWED_MEDIA_ROOTS", (tmp_path,)),
        ):
            resp = await client.get("/api/stream/audio/file?token=tok")
        assert resp.status_code == 404
        assert "File not found" in resp.json()["detail"]

    async def test_success_mp3(self, client: AsyncClient, tmp_path):
        audio_file = tmp_path / "test.mp3"
        audio_file.write_bytes(b"\x00" * 100)

        mock_service, _ = _mock_token_service(file_path=str(audio_file))
        with (
            patch("streamarr.modules.playback.routes.stream.get_play_token_service", return_value=mock_service),
            patch("streamarr.modules.playback.routes.stream._ALLOWED_MEDIA_ROOTS", (tmp_path,)),
        ):
            resp = await client.get("/api/stream/audio/file?token=tok")
        assert resp.status_code == 200
        assert "audio/mpeg" in resp.headers.get("content-type", "")
        mock_service.extend_ttl.assert_called_once()

    async def test_success_ogg(self, client: AsyncClient, tmp_path):
        audio_file = tmp_path / "test.ogg"
        audio_file.write_bytes(b"\x00" * 100)

        mock_service, _ = _mock_token_service(file_path=str(audio_file))
        with (
            patch("streamarr.modules.playback.routes.stream.get_play_token_service", return_value=mock_service),
            patch("streamarr.modules.playback.routes.stream._ALLOWED_MEDIA_ROOTS", (tmp_path,)),
        ):
            resp = await client.get("/api/stream/audio/file?token=tok")
        assert resp.status_code == 200
        assert "audio/ogg" in resp.headers.get("content-type", "")

    async def test_success_flac(self, client: AsyncClient, tmp_path):
        audio_file = tmp_path / "test.flac"
        audio_file.write_bytes(b"\x00" * 100)

        mock_service, _ = _mock_token_service(file_path=str(audio_file))
        with (
            patch("streamarr.modules.playback.routes.stream.get_play_token_service", return_value=mock_service),
            patch("streamarr.modules.playback.routes.stream._ALLOWED_MEDIA_ROOTS", (tmp_path,)),
        ):
            resp = await client.get("/api/stream/audio/file?token=tok")
        assert resp.status_code == 200
        assert "audio/flac" in resp.headers.get("content-type", "")

    async def test_success_unknown_extension(self, client: AsyncClient, tmp_path):
        audio_file = tmp_path / "test.xyz"
        audio_file.write_bytes(b"\x00" * 100)

        mock_service, _ = _mock_token_service(file_path=str(audio_file))
        with (
            patch("streamarr.modules.playback.routes.stream.get_play_token_service", return_value=mock_service),
            patch("streamarr.modules.playback.routes.stream._ALLOWED_MEDIA_ROOTS", (tmp_path,)),
        ):
            resp = await client.get("/api/stream/audio/file?token=tok")
        assert resp.status_code == 200
        assert "application/octet-stream" in resp.headers.get("content-type", "")


# ===========================================================================
# GET /{session_id}/{segment_file}
# ===========================================================================
class TestGetSegment:
    async def test_no_token(self, client: AsyncClient):
        resp = await client.get("/api/stream/test-session/test-session_000.ts")
        assert resp.status_code == 401

    async def test_invalid_token(self, client: AsyncClient):
        mock_service = _mock_token_service_invalid()
        with patch("streamarr.modules.playback.routes.stream.get_play_token_service", return_value=mock_service):
            resp = await client.get(
                "/api/stream/test-session/test-session_000.ts?token=bad"
            )
        assert resp.status_code == 401

    async def test_session_mismatch(self, client: AsyncClient):
        mock_service, _ = _mock_token_service(session_id="other-session")
        with patch("streamarr.modules.playback.routes.stream.get_play_token_service", return_value=mock_service):
            resp = await client.get(
                "/api/stream/test-session/test-session_000.ts?token=tok"
            )
        assert resp.status_code == 403

    async def test_path_traversal(self, client: AsyncClient):
        mock_service, _ = _mock_token_service(session_id="test-session")
        with patch("streamarr.modules.playback.routes.stream.get_play_token_service", return_value=mock_service):
            resp = await client.get(
                "/api/stream/test-session/../../etc/passwd.ts?token=tok"
            )
        # FastAPI may resolve the path differently, but the test exercises the route
        assert resp.status_code in (400, 404, 422)

    async def test_not_ts_file(self, client: AsyncClient):
        mock_service, _ = _mock_token_service(session_id="test-session")
        with patch("streamarr.modules.playback.routes.stream.get_play_token_service", return_value=mock_service):
            resp = await client.get(
                "/api/stream/test-session/test-session.mp4?token=tok"
            )
        assert resp.status_code == 400
        assert "Invalid segment" in resp.json()["detail"]

    async def test_segment_not_found(self, client: AsyncClient, hls):
        mock_service, _ = _mock_token_service(session_id="test-session")
        with patch(
            "streamarr.modules.playback.routes.stream.get_play_token_service",
            return_value=mock_service,
        ):
            resp = await client.get(
                "/api/stream/test-session/test-session_000.ts?token=tok"
            )
        assert resp.status_code == 404
        assert "Segment not found" in resp.json()["detail"]

    @pytest.mark.parametrize("probe", [True, False])
    async def test_segment_and_browser_readiness_probe(self, client: AsyncClient, tmp_path, hls, probe):
        hls(1)
        segment_file = tmp_path / "test-session_000.ts"
        segment_file.write_bytes(b"\x00" * 188)

        mock_service, _ = _mock_token_service(session_id="test-session")
        with patch(
            "streamarr.modules.playback.routes.stream.get_play_token_service",
            return_value=mock_service,
        ):
            resp = await client.get(
                "/api/stream/test-session/test-session_000.ts?token=tok",
                headers={"Range": "bytes=0-0"} if probe else {},
            )
        assert resp.status_code == (206 if probe else 200)
        assert resp.content == b"\x00" * (1 if probe else 188)
        if probe:
            assert resp.headers["content-range"] == "bytes 0-0/188"
        mock_service.extend_ttl.assert_called_once()

    async def test_token_from_header(self, client: AsyncClient, hls):
        mock_service, _ = _mock_token_service(session_id="test-session")
        with patch(
            "streamarr.modules.playback.routes.stream.get_play_token_service",
            return_value=mock_service,
        ):
            resp = await client.get(
                "/api/stream/test-session/test-session_000.ts",
                headers={"Authorization": "Bearer valid-token"},
            )
        # Should get 404 (segment not found) rather than 401, proving token was extracted
        assert resp.status_code == 404


# ===========================================================================
# DELETE /{session_id}
# ===========================================================================
class TestStopStream:
    async def test_no_token(self, client: AsyncClient):
        resp = await client.delete("/api/stream/test-session")
        assert resp.status_code == 401

    async def test_invalid_token(self, client: AsyncClient):
        mock_service = _mock_token_service_invalid()
        with patch("streamarr.modules.playback.routes.stream.get_play_token_service", return_value=mock_service):
            resp = await client.delete("/api/stream/test-session?token=bad")
        assert resp.status_code == 401

    async def test_session_mismatch(self, client: AsyncClient):
        mock_service, _ = _mock_token_service(session_id="other")
        with patch("streamarr.modules.playback.routes.stream.get_play_token_service", return_value=mock_service):
            resp = await client.delete("/api/stream/test-session?token=tok")
        assert resp.status_code == 403

    async def test_success_with_container(self, client: AsyncClient):
        tokens, _ = _mock_token_service(session_id="test-session")
        sessions = AsyncMock()
        sessions.terminate_session.return_value = {
            "success": True,
            "container_stopped": True,
            "temp_files_deleted": 3,
        }
        with (
            patch(
                "streamarr.modules.playback.routes.stream.get_play_token_service",
                return_value=tokens,
            ),
            patch(
                "streamarr.modules.playback.routes.stream.get_transcoding_session_service",
                return_value=sessions,
            ),
            patch(
                "streamarr.modules.playback.routes.stream.ComputingService"
            ) as cluster,
            patch(
                "streamarr.modules.media.services.media.cleanup_stream_on_stop"
            ) as extra_cleanup,
        ):
            resp = await client.delete("/api/stream/test-session?token=tok")
        assert resp.status_code == 200
        data = resp.json()
        assert data["container_stopped"] is True
        assert data["session_id"] == "test-session"
        assert data["cleanup"]["temp_cleanup"]["temp_files_deleted"] == 3
        sessions.terminate_session.assert_awaited_once_with("test-session")
        tokens.delete_token.assert_awaited_once_with("tok")
        cluster.assert_not_called()
        extra_cleanup.assert_not_called()

    async def test_runner_outage_allows_stop_retry(self, client: AsyncClient):
        tokens, _ = _mock_token_service(session_id="test-session")
        sessions = AsyncMock()
        sessions.terminate_session.side_effect = [
            {"success": False, "container_error": "Runner unavailable"},
            {"success": True, "container_stopped": True, "temp_files_deleted": 1},
        ]
        with (
            patch(
                "streamarr.modules.playback.routes.stream.get_play_token_service",
                return_value=tokens,
            ),
            patch(
                "streamarr.modules.playback.routes.stream.get_transcoding_session_service",
                return_value=sessions,
            ),
            patch(
                "streamarr.modules.playback.routes.stream.ComputingService"
            ) as cluster,
            patch(
                "streamarr.modules.media.services.media.cleanup_stream_on_stop"
            ) as extra_cleanup,
        ):
            assert (
                await client.delete("/api/stream/test-session?token=tok")
            ).status_code == 503
            tokens.delete_token.assert_not_awaited()
            sessions.delete_session.assert_not_awaited()
            assert (
                await client.delete("/api/stream/test-session?token=tok")
            ).status_code == 200
        tokens.delete_token.assert_awaited_once_with("tok")
        cluster.assert_not_called()
        extra_cleanup.assert_not_called()

    async def test_success_without_container(self, client: AsyncClient):
        mock_service, mock_token = _mock_token_service(session_id="test-session")
        mock_session_service = AsyncMock()
        mock_session_service.terminate_session.return_value = {
            "success": False,
            "missing": True,
        }
        mock_session_service.delete_session = AsyncMock()

        mock_cleanup = AsyncMock(return_value={"deleted_files": 0})

        with (
            patch("streamarr.modules.playback.routes.stream.get_play_token_service", return_value=mock_service),
            patch("streamarr.modules.playback.routes.stream.get_transcoding_session_service", return_value=mock_session_service),
            patch("streamarr.modules.playback.routes.stream.ComputingService") as mock_cs,
            patch("streamarr.modules.media.services.media.cleanup_stream_on_stop", mock_cleanup),
        ):
            mock_ctx = AsyncMock()
            mock_ctx.get_tasks_by_label = AsyncMock(return_value=[])
            mock_cs.return_value.__aenter__ = AsyncMock(return_value=mock_ctx)
            mock_cs.return_value.__aexit__ = AsyncMock(return_value=False)

            resp = await client.delete("/api/stream/test-session?token=tok")
        assert resp.status_code == 200
        data = resp.json()
        assert data["container_stopped"] is False

    async def test_expired_session_stops_its_orphaned_job(self, client: AsyncClient):
        """The source path is never forwarded to temporary file cleanup."""
        mock_service, mock_token = _mock_token_service(
            session_id="test-session", file_path="/fallback.mkv", content_id="fb-123"
        )
        mock_session_service = AsyncMock()
        mock_session_service.terminate_session.return_value = {
            "success": False,
            "missing": True,
        }

        mock_cleanup = AsyncMock(return_value={"deleted_files": 0})

        with (
            patch("streamarr.modules.playback.routes.stream.get_play_token_service", return_value=mock_service),
            patch("streamarr.modules.playback.routes.stream.get_transcoding_session_service", return_value=mock_session_service),
            patch("streamarr.modules.playback.routes.stream.ComputingService") as mock_cs,
            patch("streamarr.modules.media.services.media.cleanup_stream_on_stop", mock_cleanup),
        ):
            mock_ctx = AsyncMock()
            mock_ctx.get_tasks_by_label.return_value = [
                {"task_id": "orphan", "status": "running"}
            ]
            mock_cs.return_value.__aenter__ = AsyncMock(return_value=mock_ctx)
            mock_cs.return_value.__aexit__ = AsyncMock(return_value=False)

            resp = await client.delete("/api/stream/test-session?token=tok")
        assert resp.status_code == 200
        mock_cleanup.assert_awaited_once_with("test-session")
        mock_ctx.get_tasks_by_label.assert_awaited_once_with(
            "transcode.session_id", "test-session"
        )
        mock_ctx.terminate_task.assert_awaited_once_with("orphan")

    async def test_computing_service_exception(self, client: AsyncClient):
        """When ComputingService raises, stream should still stop successfully."""
        mock_service, mock_token = _mock_token_service(session_id="test-session")
        mock_session_service = AsyncMock()
        mock_session_service.terminate_session.return_value = {
            "success": False,
            "missing": True,
        }

        mock_cleanup = AsyncMock(return_value={"deleted_files": 0})

        with (
            patch("streamarr.modules.playback.routes.stream.get_play_token_service", return_value=mock_service),
            patch("streamarr.modules.playback.routes.stream.get_transcoding_session_service", return_value=mock_session_service),
            patch("streamarr.modules.playback.routes.stream.ComputingService") as mock_cs,
            patch("streamarr.modules.media.services.media.cleanup_stream_on_stop", mock_cleanup),
        ):
            mock_cs.return_value.__aenter__ = AsyncMock(side_effect=Exception("docker error"))
            mock_cs.return_value.__aexit__ = AsyncMock(return_value=False)

            resp = await client.delete("/api/stream/test-session?token=tok")
        assert resp.status_code == 200
        data = resp.json()
        assert data["container_stopped"] is False
