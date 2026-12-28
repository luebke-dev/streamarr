import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest

from streamarr.modules.admin.models.activity_log import ActivityLog
from streamarr.modules.libraries import tasks
from streamarr.modules.libraries.jobs.library_scan import _scan_is_due


@pytest.mark.parametrize(
    ("status", "failed", "error"),
    [
        ("completed", 0, None),
        ("completed", 1, "library scans failed"),
        ("already_running", 0, "library_scan_already_running"),
    ],
)
async def test_manual_scan_reports_the_actual_outcome(
    monkeypatch, status, failed, error
):
    report = {"status": status, "failed": failed, "added": 0}
    scan = AsyncMock(return_value=report)
    monkeypatch.setattr(tasks, "scan_libraries_impl", scan)
    if error:
        with pytest.raises(RuntimeError, match=error):
            await tasks.scan_media_libraries()
    else:
        assert await tasks.scan_media_libraries() == report
    scan.assert_awaited_once_with(force=True)


@pytest.mark.asyncio
async def test_scan_due_uses_existing_activity_log(db_session):
    library_guid = uuid.uuid4()
    assert await _scan_is_due(db_session, library_guid, 12) is True

    db_session.add(
        ActivityLog(
            event_type="library.scan",
            message="scan",
            entity_type="library",
            entity_guid=library_guid,
            created_at=datetime.now(UTC),
        )
    )
    await db_session.commit()
    assert await _scan_is_due(db_session, library_guid, 12) is False


@pytest.mark.asyncio
async def test_failed_scan_does_not_delay_next_attempt(db_session):
    library_guid = uuid.uuid4()
    db_session.add(
        ActivityLog(
            event_type="library.scan_failed",
            message="failed",
            severity="error",
            entity_type="library",
            entity_guid=library_guid,
            created_at=datetime.now(UTC) - timedelta(minutes=1),
        )
    )
    await db_session.commit()

    assert await _scan_is_due(db_session, library_guid, 12) is True
