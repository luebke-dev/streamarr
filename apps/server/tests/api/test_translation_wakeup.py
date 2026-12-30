"""Exercise commit boundaries with the real queue and a local broker double."""

import asyncio
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from streamarr.infrastructure.messaging import redis_event
from streamarr.integrations.igdb.provider import IGDB
from streamarr.modules.automation.jobs.descriptions import (
    now,
    queue_descriptions,
    run_next,
    translation_status,
)
from streamarr.modules.automation.models.assistant import (
    AssistantSettings,
    DescriptionJob,
)
from streamarr.modules.automation.services import assistant
from streamarr.modules.automation.tasks import generate_descriptions
from streamarr.modules.media.models.media import MediaExternalId, MediaItem, MediaType
from streamarr.modules.metadata import tasks
from streamarr.modules.metadata.models.media_translation import MediaItemTranslation
from streamarr.modules.metadata.services.metadata_refresh import MetadataService
from streamarr.modules.recommendations.services.trending import TrendingService
from tests.api.test_assistant import _example, response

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


@pytest.fixture
def messages(monkeypatch):
    events = AsyncMock()
    monkeypatch.setattr(redis_event, "get_redis_event_service", lambda: events)
    return events.publish_media_item_updated


async def test_game_refresh_waits_for_both_languages_and_retries(
    db_session, client, admin_headers, user_headers, signal, messages, monkeypatch
):
    db = db_session
    item = await _example(db)
    item.media_type = MediaType.GAMES
    db.add(MediaExternalId(media_item=item, provider="igdb", external_id="84"))
    settings = await db.get(AssistantSettings, 1)
    settings.config = {
        **settings.config,
        "translation": {**settings.config["translation"], "languages": ["de", "fr"]},
    }
    await db.commit()
    igdb = AsyncMock()
    igdb.get_normalized_details.return_value = IGDB.normalize_game(
        {"id": 84, "name": "Fiction", "storyline": "New story"}
    )
    monkeypatch.setattr(tasks, "configured_igdb", AsyncMock(return_value=igdb))
    monkeypatch.setattr(
        tasks, "sessionmanager", SimpleNamespace(session=lambda: nullcontext(db))
    )
    replies = AsyncMock(
        side_effect=[
            response({"translation": "Neue Geschichte"}),
            (503, {}),
            response({"translation": "Nouvelle histoire"}),
        ]
    )
    monkeypatch.setattr(assistant, "pinned_json", replies)

    async def detail(headers):
        result = await client.get(
            f"/api/media/{item.guid}?load_files=false&load_releases=false",
            headers=headers,
        )
        assert result.status_code == 200
        return result.json()

    await tasks.refresh_media_item_metadata(str(item.guid))
    await asyncio.sleep(0)
    signal.assert_awaited_once_with()
    messages.assert_not_awaited()
    pending = await detail(admin_headers)
    assert pending["last_metadata_updated_at"]
    assert pending["metadata_translation_status"] == "pending"
    assert (await detail(user_headers))["metadata_translation_status"] is None
    assert await run_next(db)
    assert await run_next(db)
    messages.assert_not_awaited()
    assert (await detail(admin_headers))["metadata_translation_status"] == "pending"
    retry = await db.scalar(select(DescriptionJob).filter_by(state="queued"))
    retry.due_at = now()
    await db.commit()
    assert await run_next(db)
    messages.assert_awaited_once_with(item.guid, "metadata_updated", {"success": True})
    assert (await detail(admin_headers))["metadata_translation_status"] is None
    assert replies.await_count == 3


async def test_failed_or_superseded_work_cannot_announce_success(
    db_session, signal, messages, monkeypatch
):
    db = db_session
    item = await _example(db)
    monkeypatch.setattr(assistant, "pinned_json", AsyncMock(return_value=(400, {})))
    assert await queue_descriptions(db, [item]) == 1
    await db.commit()
    await asyncio.sleep(0)
    signal.assert_awaited_once_with()
    assert await run_next(db)
    messages.assert_awaited_once_with(
        item.guid, "metadata_updated", {"success": False, "translation_failed": True}
    )
    assert await translation_status(db, item.guid) == "failed"
    item.description = "Another revision"
    await db.commit()
    assert await translation_status(db, item.guid) is None
    assert await queue_descriptions(db, [item]) == 1
    await db.commit()
    assert await translation_status(db, item.guid) == "pending"
    db.add(
        MediaItemTranslation(
            media_item_guid=item.guid, language="de", description="Provider"
        )
    )
    await db.commit()
    assert await translation_status(db, item.guid) is None
