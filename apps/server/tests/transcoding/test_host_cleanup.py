from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from streamarr.modules.storage.services import storage_cleanup
from streamarr.modules.transcoding.schemas.transcoding import (
    TranscodingSession,
    TranscodingSessionRead,
)
from streamarr.modules.transcoding.tasks import _stop_orphans


async def test_skip_launches_and_check_for_concurrent_registration():
    def job(sid, age, status="running"):
        return {
            "task_id": "coordinator:" + sid,
            "labels": {"transcode.session_id": sid},
            "status": status,
            "age_seconds": age,
        }

    compute, sessions = AsyncMock(), AsyncMock()
    compute.list_tasks.return_value = [
        job("starting", 1),
        job("pulling", 119, "pending"),
        job("active", 560),
        job("resumed", 239),
        job("abandoned", 401),
        job("done", 700, "completed"),
    ]
    sessions.get_all_sessions.return_value = [SimpleNamespace(session_id="active")]
    sessions.get_session.side_effect = [SimpleNamespace(is_active=True), None]
    with patch.object(storage_cleanup, "cleanup_session_temp_files") as cleanup:
        assert await _stop_orphans(compute, sessions) == {"stopped": 1, "errors": 0}
    compute.list_tasks.assert_awaited_once_with({"transcode.type": "hls"})
    assert [c.args for c in sessions.get_session.await_args_list] == [
        ("resumed",),
        ("abandoned",),
    ]
    compute.terminate_task.assert_awaited_once_with("coordinator:abandoned")
    cleanup.assert_called_once_with("abandoned")


@pytest.mark.parametrize("suffix", ["lock", "writer"])
def test_a_shared_writer_blocks_explicit_and_scheduled_cleanup(tmp_path, suffix):
    session = "episode_1"
    files = [tmp_path / f"{session}.m3u8", tmp_path / f"{session}_001.ts"]
    for entry in files:
        entry.write_text("data")
    old = tmp_path / "old_001.ts"
    old.write_text("old")
    lease = tmp_path / f".runner-{session}.{suffix}"
    lease.touch()
    assert (
        storage_cleanup.cleanup_session_temp_files(session, str(tmp_path))["deleted"]
        == 0
    )
    storage_cleanup.StorageCleanupService._cleanup_transcode_temp(str(tmp_path), 0, 0)
    assert all(f.exists() for f in files) and lease.exists()
    assert not old.exists()
    lease.unlink()
    assert (
        storage_cleanup.cleanup_session_temp_files(session, str(tmp_path))["deleted"]
        == 2
    )


def test_public_job_has_the_selected_runner_and_gpu_but_no_input_path():
    session = TranscodingSession(
        session_id="session",
        content_id="episode",
        content_type="episode",
        input_path="/library/private.mkv",
        runner_id="second",
        gpu="chosen",
        audio_stream_index=2,
        subtitle_stream_index=3,
        burn_subtitles=True,
        retry_count=1,
    )
    result = TranscodingSessionRead.from_session(session).model_dump()
    assert result["runner_id"] == "second" and result["gpu"] == "chosen"
    assert result["audio_stream_index"] == 2 and result["subtitle_stream_index"] == 3
    assert result["burn_subtitles"]
    assert "input_path" not in result and "retry_count" not in result
