"""A second database ID must never turn a failed NZB into a new source."""

from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from streamarr.modules.acquisition.services.auto_download import AutoDownloadService
from streamarr.modules.acquisition.services.release_search import ReleaseSearchService
from streamarr.modules.downloads.models.downloader import Downloader
from streamarr.modules.downloads.models.downloads import Download, DownloadStatus
from streamarr.modules.downloads.services.dispatch import reserve_download
from streamarr.modules.downloads.services.download import DownloadService
from streamarr.modules.media.models.media import (
    MediaItem,
    MediaRelease,
    MediaReleaseLink,
    MediaType,
)
from tests.downloads.album_jobs import pending

pytestmark = pytest.mark.asyncio

FIRST = "https://example.test/api?t=get&id=1"
SECOND = "https://example.test/api?t=get&id=2"


def hit(title, *urls):
    return {"title": title, "links": list(urls)}, SimpleNamespace(
        match_type="title", score=1
    )


def nzb(url):
    return MediaReleaseLink(link=url, link_type="nzb")


async def duplicates(db):
    downloader = Downloader(
        guid=uuid4(),
        type="usenet_downloader",
        label=str(uuid4()),
        host="http://example.test",
    )
    first = nzb(FIRST)
    copy = nzb(" " + FIRST)
    item = MediaItem(
        title="Episode",
        media_type=MediaType.EPISODES,
        releases=[
            MediaRelease(title=title, links=[link])
            for title, link in [("Original", first), ("Copy", copy)]
        ],
    )
    db.add_all([item, downloader])
    await db.commit()
    return downloader, item, first, copy


def candidate(downloader, link, priority=9):
    job = pending(downloader, link, priority)
    job.type = MediaType.EPISODES.value
    return job


async def test_persistence_reads_after_the_search_and_keeps_real_mirrors(db_session):
    db = db_session
    item = MediaItem(title="Episode", media_type=MediaType.EPISODES, releases=[])
    db.add(item)
    await db.commit()
    search = ReleaseSearchService(db)
    assert await search._persist_releases(item, [hit("One", FIRST, FIRST)]) == 1
    # The original item was loaded before the search and still has no offers.
    assert not item.releases
    assert (
        await search._persist_releases(
            item,
            [
                hit("One", FIRST),
                hit("Alias", " " + FIRST),
                hit("Other", FIRST, SECOND, SECOND),
            ],
        )
        == 1
    )
    assert await search._persist_releases(item, [hit("Third", SECOND)]) == 0
    assert sorted(await db.scalars(select(MediaReleaseLink.link))) == [FIRST, SECOND]


async def test_reservation_reuses_job_across_aliases_and_preserves_a_pause(db_session):
    target, _, original, alias = await duplicates(db_session)
    active = await reserve_download(db_session, candidate(target, original))
    await db_session.commit()
    assert await reserve_download(db_session, candidate(target, alias, 10)) is active
    assert active.priority == 10
    active.status = DownloadStatus.PAUSED
    active.priority = 9
    await db_session.commit()
    assert await reserve_download(db_session, candidate(target, alias, 10)) is active
    assert active.status == DownloadStatus.PAUSED and active.priority == 9
    assert await db_session.scalar(select(func.count()).select_from(Download)) == 1


@pytest.mark.parametrize("reason_on_release", [True, False])
async def test_old_blacklist_applies_to_the_same_source_only(
    db_session, reason_on_release
):
    db = db_session
    target, item, original, alias = await duplicates(db)
    denied = original.release if reason_on_release else original
    denied.blacklisted_reason = "Unreadable archive"
    await db.commit()
    auto = AutoDownloadService(db)
    assert not await auto.selection.usable_releases(item, None, {"nzb"}, set())
    assert await auto._get_best_link(alias.release) is None
    assert await reserve_download(db, candidate(target, alias)) is None
    mirror = nzb(SECOND)
    alias.release.links.append(mirror)
    other = nzb(FIRST)
    db.add(
        MediaItem(
            title="Other",
            media_type=MediaType.EPISODES,
            releases=[MediaRelease(title="Another", links=[other])],
        )
    )
    await db.commit()
    assert await auto.selection.usable_releases(item, None, {"nzb"}, set()) == [
        alias.release
    ]
    assert await auto._get_best_link(alias.release) is mirror
    assert await reserve_download(db, candidate(target, mirror))
    assert await reserve_download(db, candidate(target, other))


@pytest.mark.parametrize("transient", [False, True])
async def test_a_real_mirror_must_differ_even_for_transient_failures(
    db_session, monkeypatch, transient
):
    db = db_session
    target, _, original, _ = await duplicates(db)
    mirror = nzb(SECOND)
    original.release.links.extend([nzb(FIRST), mirror])
    job = candidate(target, original)
    job.status = DownloadStatus.FAILED
    db.add(job)
    await db.commit()
    service = DownloadService(db)
    enqueue = AsyncMock(return_value=job)
    monkeypatch.setattr(service, "add_media_download", enqueue)
    assert await service.try_alternative_link(job, "error", transient) is mirror
    enqueue.assert_awaited_once_with(
        mirror.guid, [target], job.type, job.user_guid, priority=9
    )
    assert (original.blacklisted_reason is None) is transient


@pytest.mark.parametrize("final", [DownloadStatus.FAILED, DownloadStatus.IMPORTED])
async def test_delayed_delivery_cannot_create_another_job_or_wake_a_new_one(
    db_session, monkeypatch, final
):
    db = db_session
    target, item, original, _ = await duplicates(db)
    job = candidate(target, original, priority=10)
    job.status = final
    db.add(job)
    await db.commit()
    service = DownloadService(db)
    send = AsyncMock()
    monkeypatch.setattr(service, "_dispatch_pending", send)

    async def delayed():
        return await service.add_media_download(
            original.guid, [target], item.media_type, reservation=job.guid
        )

    assert await delayed() is None
    assert await db.scalar(select(func.count()).select_from(Download)) == 1
    fresh = candidate(target, original, priority=5)
    db.add(fresh)
    await db.commit()
    assert await delayed() is None
    assert fresh.priority == 5
    send.assert_not_called()


async def test_denial_while_a_retry_is_waiting_keeps_the_same_reservation(
    db_session, monkeypatch
):
    db = db_session
    target, item, original, _ = await duplicates(db)
    job = candidate(target, original)
    job.error_reason = "Indexer HTTP 403"
    db.add(job)
    await db.commit()
    service = DownloadService(db)
    send = AsyncMock(return_value=job)
    monkeypatch.setattr(service, "_dispatch_pending", send)

    async def deliver():
        return await service.add_media_download(
            original.guid, [target], item.media_type, reservation=job.guid
        )

    assert await deliver() is None
    # Picking the same release from its detail page does not authorize a retry.
    assert (
        await service.add_media_download(original.guid, [target], item.media_type)
        is None
    )
    send.assert_not_called()
    job.error_reason = None
    await db.commit()
    assert await deliver() is job
    send.assert_awaited_once_with(job, original, [target])
    assert await db.scalar(select(func.count()).select_from(Download)) == 1
