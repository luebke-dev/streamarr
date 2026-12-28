"""Storage cleanup uses the same writer markers on every host and code path."""

import os
import time
from pathlib import Path
from unittest.mock import patch

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.media.services.media import MediaService, cleanup_stream_on_stop
from streamarr.modules.storage.services import storage_cleanup as storage


@pytest.fixture(autouse=True)
def temp_root(monkeypatch, tmp_path):
    monkeypatch.setattr("streamarr.infrastructure.storage.hls.HLS_ROOT", tmp_path)


@pytest.mark.parametrize(
    "filename", ["session.m3u8", "session_000.ts", "session_10003.ts"]
)
async def test_stop_deletes_own_playlist_and_segments(tmp_path, filename):
    output = tmp_path / filename
    output.write_bytes(b"segment")
    result = await cleanup_stream_on_stop("session")
    assert result == {
        "session_id": "session",
        "temp_cleanup": {"temp_files_deleted": 1, "temp_files_failed": 0, "errors": []},
        "library_cleanup": {},
    }
    assert not output.exists()


@pytest.mark.parametrize(
    "session", ["session", "missing", "../session", "session*", "session\n"]
)
async def test_stop_retains_unrelated_sessions_and_originals(tmp_path, session):
    originals = [
        "session_other_000.ts",
        "session_extra.ts",
        "session.mkv",
        "sprite_0.webp",
    ]
    for filename in originals:
        (tmp_path / filename).write_bytes(b"keep")
    result = await cleanup_stream_on_stop(session)
    assert result["temp_cleanup"]["temp_files_deleted"] == 0
    assert {p.name for p in tmp_path.iterdir()} == set(originals)


@pytest.mark.parametrize("marker", ["lock", "writer"])
async def test_player_stop_and_periodic_cleanup_protect_remote_jobs(
    tmp_path, db_session, marker
):
    playlist = tmp_path / "session.m3u8"
    playlist.write_bytes(b"live")
    os.utime(playlist, (0, 0))
    lease = tmp_path / f".runner-session.{marker}"
    lease.touch()
    result = await cleanup_stream_on_stop("session")
    assert result["temp_cleanup"]["temp_files_deleted"] == 0
    cleaner = storage.StorageCleanupService(db_session)
    sweep = await cleaner.cleanup_transcode_temp(str(tmp_path), max_size_gb=0)
    assert sweep["files_deleted"] == 0
    assert playlist.read_bytes() == b"live"
    lease.unlink()
    assert (await cleaner.cleanup_transcode_temp(str(tmp_path)))["files_deleted"] == 1


async def test_cleanup_counts_unlink_failure(tmp_path):
    (tmp_path / "session.m3u8").touch()
    with patch.object(Path, "unlink", side_effect=PermissionError("read-only")):
        result = await cleanup_stream_on_stop("session")
    assert result["temp_cleanup"]["temp_files_failed"] == 1
    assert len(result["temp_cleanup"]["errors"]) == 1


async def test_periodic_cleanup_only_aged_outputs(tmp_path, db_session):
    cleaner = storage.StorageCleanupService(db_session)
    assert (await cleaner.cleanup_transcode_temp(str(tmp_path)))["files_scanned"] == 0
    for filename in ["old.m3u8", "old_001.ts", "fresh.m3u8", "keep.mkv"]:
        file = tmp_path / filename
        file.write_bytes(b"data")
        if filename.startswith("old"):
            past = time.time() - 3 * 3600
            os.utime(file, (past, past))
    result = await cleaner.cleanup_transcode_temp(str(tmp_path), max_age_hours=2)
    assert result["errors"] == []
    assert result["files_scanned"] == 3 and result["files_deleted"] == 2
    assert {p.name for p in tmp_path.iterdir()} == {"keep.mkv", "fresh.m3u8"}


class TestCleanupEmptyDirs:
    """Tests for MediaService._cleanup_empty_dirs()."""

    def test_removes_empty_directory(self, tmp_path: Path, db_session: AsyncSession):
        """An empty directory is removed."""
        empty_dir = tmp_path / "empty_subdir"
        empty_dir.mkdir()

        svc = MediaService(db_session)
        svc._cleanup_empty_dirs(empty_dir, stop_at=str(tmp_path))

        assert not empty_dir.exists()

    def test_removes_nested_empty_dirs(self, tmp_path: Path, db_session: AsyncSession):
        """Nested empty directories are removed up to the stop_at boundary."""
        nested = tmp_path / "level1" / "level2"
        nested.mkdir(parents=True)

        svc = MediaService(db_session)
        svc._cleanup_empty_dirs(nested, stop_at=str(tmp_path))

        assert not nested.exists()
        assert not (tmp_path / "level1").exists()

    def test_stops_at_non_empty_dir(self, tmp_path: Path, db_session: AsyncSession):
        """A non-empty directory is not removed."""
        parent = tmp_path / "parent"
        child = parent / "child"
        child.mkdir(parents=True)
        sibling = parent / "sibling.txt"
        sibling.write_text("keep me")

        svc = MediaService(db_session)
        svc._cleanup_empty_dirs(child, stop_at=str(tmp_path))

        assert not child.exists()  # empty child removed
        assert parent.exists()  # non-empty parent stays

    def test_stops_at_stop_at_boundary(self, tmp_path: Path, db_session: AsyncSession):
        """Directory matching stop_at is never removed."""
        boundary = tmp_path / "boundary"
        boundary.mkdir()

        svc = MediaService(db_session)
        svc._cleanup_empty_dirs(boundary, stop_at=str(boundary))

        # The boundary itself should remain
        assert boundary.exists()

    def test_nonexistent_dir_does_not_raise(
        self, tmp_path: Path, db_session: AsyncSession
    ):
        """Passing a nonexistent path does not raise an exception."""
        svc = MediaService(db_session)
        svc._cleanup_empty_dirs(tmp_path / "nonexistent", stop_at=str(tmp_path))


async def test_long_playback_is_protected_after_encoding_and_during_outage(
    tmp_path, db_session
):
    from types import SimpleNamespace

    from streamarr.modules.transcoding.services.transcoding_session import (
        get_transcoding_session_service,
    )

    media = tmp_path / "long_002.ts"
    media.write_bytes(b"playing")
    unrelated = tmp_path / "unmanaged.ts"
    unrelated.touch()
    os.utime(media, (0, 0))
    cleaner = storage.StorageCleanupService(db_session)
    with patch.object(get_transcoding_session_service(), "get_all_sessions") as live:
        live.side_effect = [
            [SimpleNamespace(session_id="long")],
            OSError("Redis unavailable"),
            [],
        ]
        for _ in range(2):
            assert (await cleaner.cleanup_transcode_temp(str(tmp_path), max_size_gb=0))[
                "files_deleted"
            ] == 0
            assert media.read_bytes() == b"playing"
        assert (await cleaner.cleanup_transcode_temp(str(tmp_path), max_size_gb=0))[
            "files_deleted"
        ] == 1
        assert unrelated.exists()
