"""Deferred work is selected in batches and routed according to local availability."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker

from streamarr.core.database import sessionmanager
from streamarr.infrastructure.messaging.broker import broker
from streamarr.modules.acquisition import tasks
from streamarr.modules.media.models.media import MediaFile, MediaItem, MediaType
from tests.sql_queries import record_sql


@pytest.mark.asyncio
async def test_deferred_jobs_batch_and_route(
    db_session, test_db_engine, monkeypatch, task_outbox
):
    now = datetime.now(UTC)
    items = [
        MediaItem(
            guid=uuid4(),
            media_type=MediaType.MOVIES,
            title=f"Movie {i}",
            monitored=i != 2,
            deferred_until=now - timedelta(minutes=45 - i),
        )
        for i in range(26)
    ]
    db_session.add_all(items)
    db_session.add(
        MediaFile(
            media_item_guid=items[0].guid,
            file_path="/fixture/path",
            file_size=10,
        )
    )
    await db_session.commit()
    monkeypatch.setattr(
        sessionmanager,
        "_sessionmaker",
        async_sessionmaker(test_db_engine, expire_on_commit=False),
    )
    with record_sql(db_session, selects_only=True) as reads:
        await tasks.deferred_media()
    assert len(reads) == 1
    messages = [
        broker.formatter.loads(call.args[0].message)
        for call in task_outbox.await_args_list
    ]
    assert len(messages) == 1 + 23 * 2
    assert messages[0].task_name == tasks.run_upgrade_search.task_name
    assert messages[0].args[0] == str(items[0].guid)
    assert messages[1].task_name == tasks.search_media_item_releases.task_name
    assert messages[1].kwargs["force"] is True
    assert messages[2].task_name == tasks.auto_download_media_item.task_name
    assert messages[2].kwargs["backfill"] is True
    assert all(
        m.args[0] not in {str(items[2].guid), str(items[-1].guid)} for m in messages
    )
    for index in (0, 1, 2, 24, 25):
        await db_session.refresh(items[index])
        assert (items[index].deferred_until is not None) == (index == 25)
