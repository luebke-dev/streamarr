"""Exercise the queued favorite workflow with a delayed, isolated indexer."""

import asyncio
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker

from streamarr.core.database import sessionmanager
from streamarr.infrastructure.messaging.broker import broker
from streamarr.infrastructure.observability.monitoring import enqueue_backfill
from streamarr.modules.acquisition import tasks
from streamarr.modules.acquisition.services.auto_download import AutoDownloadService
from streamarr.modules.acquisition.services.release_search import ReleaseSearchService
from streamarr.modules.collections.services.list import ListService
from streamarr.modules.downloads.models.downloader import Downloader
from streamarr.modules.media.models.media import (
    MediaFile,
    MediaItem,
    MediaRelease,
    MediaReleaseLink,
    MediaType,
)
from streamarr.modules.settings.services.store import SettingsService

pytestmark = pytest.mark.asyncio


def offer(item, title, source=None):
    metadata = {"resolution": "1080p"}
    if source:
        metadata["source"] = source
    return MediaRelease(
        media_item_guid=item,
        title=title,
        release_metadata=metadata,
        links=[MediaReleaseLink(link="https://test.invalid/release", link_type="nzb")],
    )


@pytest.mark.parametrize(
    "outcome",
    ["suitable", "unknown", "empty", "removed", "arrived", "disabled", "failure"],
)
async def test_backfill_search_finishes_before_favorite_selection(
    db_session, test_db_engine, test_user, monkeypatch, task_outbox, outcome
):
    monkeypatch.setattr(
        sessionmanager,
        "_sessionmaker",
        async_sessionmaker(test_db_engine, expire_on_commit=False),
    )
    await SettingsService(db_session).set_many(
        {
            "automation.favorites_autodownload_enabled": True,
            "quality.profile.favorites.movies": {"items": [{"id": "webdl-1080p"}]},
        }
    )
    item = MediaItem(
        title="Feature",
        media_type=MediaType.MOVIES,
        monitored=True,
        monitored_source="favorite",
    )
    db_session.add_all(
        [
            item,
            Downloader(
                type="usenet_downloader", label="Test", host="http://test.invalid"
            ),
        ]
    )
    await db_session.flush()
    guid, owner = item.guid, test_user.guid
    if outcome != "empty":
        db_session.add(offer(guid, "Feature.1080p.CAM", "cam"))
    await db_session.commit()
    await ListService(db_session).change_favorite(owner, guid, "MOVIE", True)
    await db_session.commit()
    task_outbox.reset_mock()
    assert await enqueue_backfill([guid], str(owner)) == 1
    task_outbox.assert_awaited_once()
    message = broker.formatter.loads(task_outbox.await_args.args[0].message)
    assert message.task_name == tasks.auto_download_media_item.task_name
    assert message.kwargs["backfill"]

    queue = AsyncMock(return_value=None)
    monkeypatch.setattr(AutoDownloadService, "queue_plan", queue)
    started, finish = asyncio.Event(), asyncio.Event()
    calls = []

    async def search(service, item_id, user_id, *, force):
        calls.append((item_id, user_id, force))
        started.set()
        await finish.wait()
        if outcome == "failure":
            raise RuntimeError("indexer unavailable")
        if outcome == "empty":
            return
        if outcome == "removed":
            await ListService(service.db).change_favorite(owner, guid, "MOVIE", False)
        if outcome == "disabled":
            await SettingsService(service.db).set_many(
                {"automation.favorites_autodownload_enabled": False}
            )
        if outcome == "arrived":
            service.db.add(
                MediaFile(media_item_guid=guid, file_path="/fixture/local.mkv")
            )
        service.db.add(offer(guid, "Feature.1080p.NLSubs"))
        if outcome != "unknown":
            service.db.add(offer(guid, "Feature.1080p.WEB-DL", "web-dl"))
        await service.db.commit()

    monkeypatch.setattr(ReleaseSearchService, "search_and_store_releases", search)
    task = asyncio.create_task(
        tasks.auto_download_media_item(*message.args, **message.kwargs)
    )
    try:
        await asyncio.wait_for(started.wait(), timeout=2)
        queue.assert_not_awaited()
    finally:
        finish.set()
        if outcome == "failure":
            with pytest.raises(RuntimeError, match="indexer unavailable"):
                await task
        else:
            await task

    assert calls == [(str(guid), str(owner), True)]
    if outcome == "suitable":
        queue.assert_awaited_once()
        plan, user = queue.await_args.args
        assert user == str(owner)
        assert plan.release.title == "Feature.1080p.WEB-DL"
        assert queue.await_args.kwargs["backfill"]
    else:
        queue.assert_not_awaited()
