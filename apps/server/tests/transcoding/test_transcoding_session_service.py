"""Tests for TranscodingSessionService (Redis-backed session management)."""

import uuid
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import fakeredis.aioredis
import pytest
import pytest_asyncio

from streamarr.modules.transcoding.schemas.transcoding import (
    TranscodingSessionCreate,
)
from streamarr.modules.transcoding.services.transcoding_session import (
    TranscodingSessionService,
)

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _create_session_data(
    session_id: str = "sess_001",
    user_guid: str | None = None,
    content_type: str = "movie",
) -> TranscodingSessionCreate:
    return TranscodingSessionCreate(
        session_id=session_id,
        user_guid=uuid.uuid4() if user_guid is None else uuid.UUID(user_guid),
        user_name="Test User",
        content_type=content_type,
        content_id=uuid.uuid4(),
        content_title="Test Movie",
        video_codec="h264",
        audio_codec="aac",
    )


@pytest_asyncio.fixture
async def service() -> TranscodingSessionService:
    return TranscodingSessionService(
        fakeredis.aioredis.FakeRedis(decode_responses=True)
    )


# ---------------------------------------------------------------------------
# create / get
# ---------------------------------------------------------------------------


class TestSessionCRUD:
    @pytest.mark.asyncio
    async def test_create_session(self, service: TranscodingSessionService):
        data = _create_session_data()
        session = await service.create_session(data)

        assert session.session_id == "sess_001"
        assert session.content_type == "movie"
        assert session.is_active is True
        assert session.status == "active"

    @pytest.mark.asyncio
    async def test_get_session(self, service: TranscodingSessionService):
        data = _create_session_data()
        await service.create_session(data)

        result = await service.get_session("sess_001")
        assert result is not None
        assert result.session_id == "sess_001"

    @pytest.mark.asyncio
    async def test_get_session_not_found(self, service: TranscodingSessionService):
        result = await service.get_session("nonexistent")
        assert result is None

    @pytest.mark.asyncio
    async def test_delete_session(self, service: TranscodingSessionService):
        data = _create_session_data()
        await service.create_session(data)

        result = await service.delete_session("sess_001")
        assert result is True

        session = await service.get_session("sess_001")
        assert session is None


# ---------------------------------------------------------------------------
# Update operations
# ---------------------------------------------------------------------------


class TestSessionUpdates:
    @pytest.mark.asyncio
    async def test_update_session_access(self, service: TranscodingSessionService):
        data = _create_session_data()
        await service.create_session(data)

        result = await service.update_session_access("sess_001")
        assert result is True

    @pytest.mark.asyncio
    async def test_update_session_access_not_found(
        self, service: TranscodingSessionService
    ):
        result = await service.update_session_access("nonexistent")
        assert result is False

    @pytest.mark.asyncio
    async def test_update_session_container(self, service: TranscodingSessionService):
        data = _create_session_data()
        await service.create_session(data)

        result = await service.update_session_container("sess_001", "container_abc")
        assert result is True

        session = await service.get_session("sess_001")
        assert session.container_id == "container_abc"

    @pytest.mark.asyncio
    async def test_update_session_container_not_found(
        self, service: TranscodingSessionService
    ):
        result = await service.update_session_container("nonexistent", "cont")
        assert result is False


# ---------------------------------------------------------------------------
# State transitions
# ---------------------------------------------------------------------------


class TestSessionStates:
    @pytest.mark.asyncio
    async def test_increment_retry(self, service: TranscodingSessionService):
        data = _create_session_data()
        await service.create_session(data)

        count = await service.increment_retry("sess_001")
        assert count == 1

        count = await service.increment_retry("sess_001")
        assert count == 2

        session = await service.get_session("sess_001")
        assert session.status == "restarting"
        assert session.retry_count == 2

    @pytest.mark.asyncio
    async def test_increment_retry_not_found(self, service: TranscodingSessionService):
        count = await service.increment_retry("nonexistent")
        assert count == -1

    @pytest.mark.asyncio
    async def test_mark_failed(self, service: TranscodingSessionService):
        data = _create_session_data()
        await service.create_session(data)

        result = await service.mark_failed("sess_001")
        assert result is True

        session = await service.get_session("sess_001")
        assert session.status == "failed"
        assert session.is_active is False

    @pytest.mark.asyncio
    async def test_mark_failed_not_found(self, service: TranscodingSessionService):
        result = await service.mark_failed("nonexistent")
        assert result is False

    @pytest.mark.asyncio
    async def test_mark_active(self, service: TranscodingSessionService):
        data = _create_session_data()
        await service.create_session(data)
        await service.mark_failed("sess_001")

        result = await service.mark_active("sess_001", container_id="new_container")
        assert result is True

        session = await service.get_session("sess_001")
        assert session.status == "active"
        assert session.is_active is True
        assert session.container_id == "new_container"


# ---------------------------------------------------------------------------
# Listing sessions
# ---------------------------------------------------------------------------


class TestSessionListing:
    @pytest.mark.asyncio
    async def test_get_all_sessions(self, service: TranscodingSessionService):
        await service.create_session(_create_session_data("sess_001"))
        await service.create_session(_create_session_data("sess_002"))

        sessions = await service.get_all_sessions()
        assert len(sessions) == 2

    @pytest.mark.asyncio
    async def test_get_all_sessions_active_only(
        self, service: TranscodingSessionService
    ):
        await service.create_session(_create_session_data("sess_001"))
        await service.create_session(_create_session_data("sess_002"))
        await service.mark_failed("sess_002")

        active = await service.get_all_sessions(active_only=True)
        assert len(active) == 1
        assert active[0].session_id == "sess_001"

    @pytest.mark.asyncio
    async def test_get_user_sessions(self, service: TranscodingSessionService):
        user_guid = str(uuid.uuid4())
        data = _create_session_data("sess_001", user_guid=user_guid)
        await service.create_session(data)
        await service.create_session(_create_session_data("sess_002"))

        user_sessions = await service.get_user_sessions(user_guid)
        assert len(user_sessions) == 1

    @pytest.mark.asyncio
    async def test_terminate_session(self, service: TranscodingSessionService):
        data = _create_session_data("sess_001")
        await service.create_session(data)

        # Terminate without a container (no Docker call)
        result = await service.terminate_session("sess_001")
        assert result["success"] is True

        session = await service.get_session("sess_001")
        assert session is None

    @pytest.mark.asyncio
    async def test_terminate_session_not_found(
        self, service: TranscodingSessionService
    ):
        result = await service.terminate_session("nonexistent")
        assert result["success"] is False

    @pytest.mark.asyncio
    async def test_terminate_session_cleans_its_temp_files(
        self, service: TranscodingSessionService
    ):
        """Segments are hundreds of MB; the Redis entry is the only index to them."""
        await service.create_session(_create_session_data("sess_001"))

        with patch(
            "streamarr.modules.storage.services.storage_cleanup.cleanup_session_temp_files",
            MagicMock(return_value={"deleted": 3, "errors": 0}),
        ) as cleanup:
            result = await service.terminate_session("sess_001")

        cleanup.assert_called_once_with("sess_001")
        assert result["temp_files_deleted"] == 3

    @pytest.mark.asyncio
    async def test_mark_failed_cleans_its_temp_files(
        self, service: TranscodingSessionService
    ):
        """A failed session is never swept again, so nothing else would clean it."""
        await service.create_session(_create_session_data("sess_001"))

        with patch(
            "streamarr.modules.storage.services.storage_cleanup.cleanup_session_temp_files",
            MagicMock(return_value={"deleted": 0, "errors": 0}),
        ) as cleanup:
            await service.mark_failed("sess_001")

        cleanup.assert_called_once_with("sess_001")


def _runner_session():
    info = _create_session_data()
    info.runtime_type = "coordinator"
    info.runner_id = "default"
    info.container_id = "coordinator:default:" + "1" * 32
    return info


RUNNER = "streamarr.modules.transcoding.services.transcoding_session."


@pytest.mark.asyncio
async def test_logs_status_and_termination_are_addressed_to_job_owner(
    service, tmp_path, monkeypatch
):
    session = await service.create_session(_runner_session())
    monkeypatch.setattr(
        "streamarr.modules.storage.services.storage_cleanup.TEMP_DIR",
        tmp_path,
        raising=False,
    )
    response = {"logs": "one\ntwo\nthree\n", "status": "running", "gpu": "2" * 16}
    with patch(RUNNER + "job_request", return_value=response) as request:
        assert await service.get_session_logs(session, 2) == "two\nthree"
        request.assert_awaited_once_with(session.container_id)
        assert await service.get_session_runtime_status(session) == {
            "coordinator": {"host": "default", "status": "running", "gpu": "2" * 16}
        }
        stop = await service.terminate_session(session.session_id)
        assert stop["success"] and stop["container_stopped"]
        request.assert_awaited_with(session.container_id, "DELETE")
        assert await service.get_session(session.session_id) is None


@pytest.mark.asyncio
async def test_disconnected_runner_never_causes_deletion_of_a_writable_playlist(
    service,
):
    session = await service.create_session(_runner_session())
    with (
        patch(RUNNER + "job_request", side_effect=TimeoutError),
        patch(
            "streamarr.modules.storage.services.storage_cleanup.cleanup_session_temp_files"
        ) as cleanup,
    ):
        assert "unavailable" in await service.get_session_logs(session)
        assert "coordinator_error" in await service.get_session_runtime_status(session)
        assert not (await service.terminate_session(session.session_id))["success"]
        assert await service.get_session(session.session_id)
        cleanup.assert_not_called()


@pytest.mark.asyncio
async def test_read_only_live_inventory_uses_one_snapshot_for_all_jobs(service):
    info = _runner_session()
    await service.create_session(info)
    other = info.model_copy(
        update={
            "session_id": "other",
            "runner_id": "b" * 32,
            "container_id": "coordinator:" + "b" * 32 + ":" + "3" * 32,
        }
    )
    await service.create_session(other)
    jobs = [{"task_id": info.container_id, "status": "running"}]
    with patch(
        RUNNER + "collect_jobs", return_value=(jobs, {other.runner_id})
    ) as inventory:
        response = await service.get_sessions_with_status(
            active_only=True, auto_cleanup=False
        )
        inventory.assert_awaited_once_with()
        assert {s.session_id: s.container_status for s in response.sessions} == {
            "sess_001": "running",
            "other": "unknown",
        }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("state", "age", "active", "removed"),
    [
        ("offline", 700, True, 0),
        ("running", 700, True, 0),
        ("failed", 20, True, 0),
        ("failed", 700, True, 1),
        ("missing", 700, False, 0),
        ("missing", 700, True, 1),
    ],
)
async def test_prune_only_idle_stopped_jobs_on_reachable_hosts(
    service, state, age, active, removed
):
    from datetime import timedelta

    info = _runner_session()
    session = await service.create_session(info)
    session.is_active = active
    session.last_accessed_at = datetime.now(UTC) - timedelta(seconds=age)
    r = await service._get_redis()
    await r.set(service._get_session_key(session.session_id), session.model_dump_json())
    jobs = (
        []
        if state in ("offline", "missing")
        else [{"task_id": info.container_id, "status": state}]
    )
    with (
        patch(
            RUNNER + "collect_jobs",
            return_value=(jobs, {"default"} if state == "offline" else set()),
        ),
        patch(
            "streamarr.modules.storage.services.storage_cleanup.cleanup_session_temp_files"
        ) as cleanup,
    ):
        assert await service.cleanup_stale_sessions() == removed
        assert cleanup.call_count == removed


@pytest.mark.asyncio
async def test_unreachable_runner_is_not_a_bad_movie(service):
    from streamarr.modules.computing.services.runners import Unavailable

    session = await service.create_session(_runner_session())
    restart = AsyncMock(side_effect=Unavailable("storage lease"))
    assert (
        await service.recover_crashed_session(session, 1, restart_fn=restart)
        == "skipped"
    )
    assert (await service.get_session(session.session_id)).retry_count == 0
    assert not await service.is_quarantined(session.content_id)


@pytest.mark.asyncio
async def test_runner_move_keeps_start_and_retry_count(service):
    session = await service.create_session(_runner_session())

    async def move(current):
        replacement = _runner_session()
        replacement.runner_id = "a" * 32
        replacement.content_id = uuid.UUID(str(current.content_id))
        replacement.container_id = "coordinator:" + "a" * 32 + ":" + "3" * 32
        await service.create_session(replacement, replacing=current.container_id)

    assert (
        await service.recover_crashed_session(session, 3, restart_fn=move)
        == "restarted"
    )
    moved = await service.get_session(session.session_id)
    assert moved.retry_count == 1 and moved.started_at == session.started_at
    assert moved.runner_id == "a" * 32 and moved.status == "active"


@pytest.mark.asyncio
async def test_stopped_session_cannot_return_during_recovery(service):
    from streamarr.modules.computing.services.runners import Unavailable

    session = await service.create_session(_runner_session())
    sid = session.session_id
    assert await service.increment_retry(sid, expected=session) == 1
    assert await service.increment_retry(sid, expected=session) == 0
    await service.delete_session(sid)
    with pytest.raises(Unavailable):
        await service.create_session(_runner_session(), replacing=session.container_id)
    assert await service.get_session(sid) is None


@pytest.mark.asyncio
async def test_stop_received_by_old_runner_cannot_forget_a_new_owner(service):
    first = await service.create_session(_runner_session())
    second = _runner_session()
    second.runner_id = "e" * 32
    second.container_id = f"coordinator:{second.runner_id}:" + "f" * 32

    async def replaced(*_args):
        await service.create_session(second)

    with patch(RUNNER + "job_request", side_effect=replaced):
        result = await service.terminate_session(first.session_id)
    assert not result["success"]
    assert (
        await service.get_session(first.session_id)
    ).container_id == second.container_id
