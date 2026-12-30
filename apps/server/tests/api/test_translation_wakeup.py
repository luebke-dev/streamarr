"""Exercise commit boundaries with the real queue and a local broker double."""

import asyncio
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from streamarr.integrations.igdb.provider import IGDB
from streamarr.modules.automation.jobs.descriptions import queue_descriptions
from streamarr.modules.automation.models.assistant import DescriptionJob
from streamarr.modules.automation.tasks import generate_descriptions
from streamarr.modules.media.models.media import MediaItem, MediaType
from streamarr.modules.metadata.services.metadata_refresh import MetadataService
from streamarr.modules.recommendations.services.trending import TrendingService
from tests.api.test_assistant import _example

pytestmark = pytest.mark.asyncio


@pytest.fixture
def signal(monkeypatch):
    sender = AsyncMock()
    monkeypatch.setattr(generate_descriptions, "kiq", sender)
    return sender


async def test_batch_is_visible_before_one_content_free_wakeup(db_session, signal):
    db = db_session
    a = await _example(db)
    b = MediaItem(title="Other", media_type=MediaType.MOVIES, description="Another")
    db.add(b)
    async with db.begin_nested():
        assert await queue_descriptions(db, [a]) == 1
        assert await queue_descriptions(db, [b]) == 1
    await asyncio.sleep(0)
    signal.assert_not_awaited()
    await db.commit()
    await asyncio.sleep(0)
    signal.assert_awaited_once_with()
    assert await queue_descriptions(db, [a, b]) == 0
    await db.commit()
    await asyncio.sleep(0)
    signal.assert_awaited_once_with()


async def test_discarded_import_never_wakes_on_a_later_commit(db_session, signal):
    db = db_session
    item = await _example(db)
    inner = await db.begin_nested()
    assert await queue_descriptions(db, [item]) == 1
    await inner.rollback()
    await db.commit()
    assert await queue_descriptions(db, [item]) == 1
    await db.rollback()
    await db.commit()
    await asyncio.sleep(0)
    signal.assert_not_awaited()
    assert (await db.scalar(select(DescriptionJob))) is None


async def test_queue_survives_dispatch_failure_and_remains_due(db_session, signal):
    db = db_session
    item = await _example(db)
    signal.side_effect = RuntimeError("test broker offline")
    assert await queue_descriptions(db, [item]) == 1
    await db.commit()
    await asyncio.sleep(0)
    signal.assert_awaited_once_with()
    job = (await db.scalars(select(DescriptionJob))).one()
    assert job.state == "queued" and job.attempts == 0


async def test_trending_import_and_manual_story_edit_use_one_translation_per_revision(
    db_session, signal
):
    db = db_session
    await _example(db)
    igdb = AsyncMock()
    data = {
        "id": 84,
        "name": "Fiction",
        "storyline": "First story",
        "summary": "Summary",
    }
    igdb.get_trending_games.return_value = [data]
    charts = TrendingService(db)
    await charts.update_trending_games_list(igdb)
    await asyncio.sleep(0)
    signal.assert_awaited_once_with()
    job = (await db.scalars(select(DescriptionJob))).one()
    first = job.source_revision
    item = await db.get(MediaItem, job.item_guid)
    assert item.description == "First story"
    await charts.update_trending_games_list(igdb)
    await asyncio.sleep(0)
    signal.assert_awaited_once_with()
    details = IGDB.normalize_game({**data, "storyline": "New story"})
    await MetadataService(db).fill_game_metadata([(item, details)], refresh=True)
    await db.commit()
    await asyncio.sleep(0)
    await db.refresh(job)
    assert signal.await_count == 2
    assert job.source_revision != first and job.state == "queued"
