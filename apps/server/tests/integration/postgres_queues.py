"""Opt-in concurrency checks for migrated PostgreSQL using disposable test data.

Run via python -m tests.integration.postgres_queues. A regular application
database is never a fallback for PYTEST_INSTALLATION_DATABASE_URL.
"""

import asyncio
import json
import os
import sys
from collections import Counter
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import streamarr.runtime.models  # noqa: F401
from streamarr.modules.automation.jobs.descriptions import (
    cancel,
    queue_descriptions,
    run_next,
)
from streamarr.modules.automation.models.assistant import AssistantSettings
from streamarr.modules.automation.models.assistant import DescriptionJob as Job
from streamarr.modules.automation.services import assistant
from streamarr.modules.media.models.media import MediaItem
from streamarr.modules.metadata.models.media_translation import (
    MediaItemTranslation as Provider,
)
from streamarr.modules.metadata.services.translation import TranslationService
from tests.downloads.album_jobs import offers, pending
from tests.gaming.fixtures.concurrent_installation import verify_installations


async def run():
    engine = create_async_engine(
        os.environ["PYTEST_INSTALLATION_DATABASE_URL"], pool_size=25, max_overflow=0
    )
    if (
        engine.url.host != "127.0.0.1"
        or engine.url.database != "issue_migration"
        or engine.url.username != "issue_migration"
        or engine.url.query
        or engine.url.drivername != "postgresql+asyncpg"
    ):
        raise ValueError(
            "This test requires a disposable local issue_migration database"
        )
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with asyncio.timeout(90):
            await verify_installations(factory)
            await verify_translations(factory)
            await verify_album_claims(factory)
            await verify_source_claims(factory)
            await verify_import_recovery(factory)
            await verify_pending_video_registrations(factory)
    finally:
        await engine.dispose()


async def verify_album_claims(factory):
    from streamarr.modules.downloads.services.dispatch import reserve_download
    from streamarr.modules.music.services.album_evidence import _claimed
    from streamarr.modules.playback.queries import current_download

    async with factory() as db:
        target, album, songs, links = await offers(db, tracks=16)
        songs[2].extra_data = {"isrcs": ["ZZTST2600003"]}
        await db.commit()
        assert await _claimed(db, {"ZZTST2600003"})
        assert not await _claimed(db, {"ZZALT2600003"})

    async def claim(ix):
        async with factory() as session:
            candidate = pending(target, links[ix % 16], 10 if ix == 12 else 5)
            row = await reserve_download(session, candidate)
            await session.commit()
            return row.guid

    keys = set(await asyncio.gather(*(claim(i) for i in range(32))))
    assert len(keys) == 1, "Different songs must reserve exactly one album job"
    async with factory() as session:
        for item in [album, *songs]:
            job = await current_download(session, item.guid)
            assert job.guid in keys and job.priority == 10 and job.title == album.title


async def verify_source_claims(factory):
    """Make all searches observe the same initial state before they write."""
    import streamarr.runtime.registry  # noqa: F401
    from streamarr.modules.acquisition.services.release_search import (
        ReleaseSearchService,
    )
    from streamarr.modules.downloads.models.downloads import Download
    from streamarr.modules.downloads.services.dispatch import reserve_download
    from tests.downloads.test_release_sources import SECOND, candidate, duplicates, hit

    async with factory() as db:
        target, item, first, alias = await duplicates(db)

    ready = asyncio.Barrier(8)

    async def persist(index):
        async with factory() as db:
            search = ReleaseSearchService(db)
            snapshot = await search.load_media_item(str(item.guid))
            await ready.wait()
            return await search._persist_releases(
                snapshot, [hit(f"Hit {index}", SECOND)]
            )

    assert sum(await asyncio.gather(*(persist(i) for i in range(8)))) == 1

    async def claim(index):
        async with factory() as db:
            job = candidate(
                target, first if index % 2 else alias, 10 if index == 9 else 9
            )
            reserved = await reserve_download(db, job)
            await db.commit()
            return reserved.guid

    keys = set(await asyncio.gather(*(claim(i) for i in range(24))))
    assert len(keys) == 1
    async with factory() as db:
        job = await db.get(Download, keys.pop())
        assert job.priority == 10
        job.external_id = str(job.guid)
        job.dispatch_started_at = datetime.now(UTC).replace(tzinfo=None)
        job.error_reason = "Indexer HTTP 403"
        await db.commit()
    await verify_admin_retry(factory, job.guid)
    sys.stdout.write(
        "OK concurrent release searches, duplicate links and admin retries\n"
    )


async def verify_admin_retry(factory, job_id):
    from streamarr.infrastructure.storage import capacity
    from streamarr.modules.downloads.services.download import DownloadService
    from tests.downloads.test_fast_recovery import refusal

    peer = AsyncMock()
    peer.get_control.return_value = {"paused": False}
    peer.get_job.side_effect = refusal(404)
    peer.add_by_url.return_value = {"job_id": str(job_id)}
    ready = asyncio.Barrier(12)

    async def retry():
        async with factory() as db:
            await ready.wait()
            return await DownloadService(db).retry_denied_submission(job_id)

    with (
        patch.object(DownloadService, "get_downloader_client", return_value=peer),
        patch.object(capacity, "download_blockers", new=AsyncMock(return_value=[])),
    ):
        assert sum(await asyncio.gather(*(retry() for _ in range(12)))) == 1
    peer.get_job.assert_awaited_once_with(str(job_id))
    peer.add_by_url.assert_awaited_once()
    assert peer.add_by_url.await_args.kwargs == {"job_id": str(job_id), "priority": 10}


async def verify_import_recovery(factory):
    """Keep a slow import exclusive across commits without blocking other jobs."""
    from streamarr.modules.downloads.models.downloader import Downloader
    from streamarr.modules.downloads.models.downloads import Download, DownloadStatus
    from streamarr.modules.downloads.services.download import DownloadService
    from streamarr.modules.downloads.services.import_delivery import (
        MAX_DELIVERIES,
        resume_imports,
    )

    active, interrupted = uuid4(), uuid4()
    path = "/downloads/fixture"
    overdue = datetime.now(UTC).replace(tzinfo=None) - timedelta(hours=1)
    async with factory() as db:
        target = Downloader(
            guid=uuid4(), type="usenet_downloader", label=str(uuid4()), host="mock"
        )
        db.add(target)
        await db.flush()
        for guid, attempt in ((active, MAX_DELIVERIES), (interrupted, 1)):
            db.add(
                Download(
                    guid=guid,
                    external_id=str(guid),
                    title="Fixture",
                    type="movies",
                    downloader_id=target.guid,
                    status=DownloadStatus.COMPLETED,
                    import_due_at=overdue,
                    import_receipt={"path": path, "files": None, "attempt": attempt},
                )
            )
        await db.commit()

    started, finish = asyncio.Event(), asyncio.Event()
    copies = []

    async def place(service, job, *_):
        copies.append(job.guid)
        assert copies == [active], "duplicate delivery reached file placement"
        await service.db.commit()  # Registration releases the original row lock.
        started.set()
        await asyncio.wait_for(finish.wait(), timeout=20)
        await service.downloads.mark_as_imported(job)
        return {"success": True, "files_imported": 1}

    async def deliver():
        async with factory() as db:
            return await DownloadService(db).handle_completed_download(
                str(active), path, download_guid=str(active)
            )

    from streamarr.modules.downloads.services.importer import DownloadImporter

    with patch.object(DownloadImporter, "import_from_storage", place):
        first = asyncio.create_task(deliver())
        try:
            async with asyncio.timeout(12):
                await started.wait()
                task = AsyncMock()
                async with factory() as db:
                    await resume_imports(db, task)
                    task.kiq.assert_awaited_once_with(
                        str(interrupted), path, None, str(interrupted)
                    )
                    job = await db.get(Download, active)
                    assert job.status == DownloadStatus.COMPLETED
                    assert job.import_receipt["attempt"] == MAX_DELIVERIES
                duplicates = await asyncio.gather(*(deliver() for _ in range(30)))
                assert all(result["import_in_progress"] for result in duplicates)
        finally:
            finish.set()
            result = await first
        assert result["files_imported"] == 1
        assert (await deliver())["already_imported"]
        assert copies == [active]
    sys.stdout.write("OK 31 deliveries, one copy, only the interrupted job retried\n")


async def verify_pending_video_registrations(factory):
    """Concurrent imports without release IDs may share one multi-episode file."""
    from streamarr.modules.libraries.services.video_import import _register_video
    from streamarr.modules.media.models.media import MediaFile, MediaType

    episodes = [uuid4(), uuid4()]
    async with factory() as db:
        for guid in episodes:
            db.add(MediaItem(guid=guid, media_type=MediaType.EPISODES, title="Fixture"))
        await db.commit()

    async def register(guid):
        async with factory() as db:
            file = MediaFile(
                guid=uuid4(),
                media_item_guid=guid,
                file_path="/downloads/fixture/S01E01E02.mkv",
                file_name="S01E01E02.mkv",
                file_size=123,
            )
            return (await _register_video(db, file)).guid

    results = await asyncio.gather(*(register(guid) for guid in episodes * 12))
    assert len(set(results[::2])) == len(set(results[1::2])) == 1
    assert results[0] != results[1]
    async with factory() as db:
        ids = await db.scalars(
            select(MediaFile.guid).where(MediaFile.media_item_guid.in_(episodes))
        )
        assert sorted(ids) == sorted(set(results))
    sys.stdout.write("OK 24 unlinked imports, one file registration per episode\n")


async def verify_translations(factory):
    async with factory() as db:
        if await db.scalar(select(AssistantSettings.id)) or await db.scalar(
            select(Job.guid)
        ):
            raise ValueError("Expecting empty tables")
        config = assistant.AssistantConfig.model_validate(
            {
                "endpoint": "https://model.invalid/v1",
                "translation": {
                    "model": "fixture",
                    "enabled": True,
                    "languages": ["de", "fr"],
                },
            }
        )
        db.add(AssistantSettings(id=1, config=config.model_dump()))
        items = [
            MediaItem(
                guid=uuid4(),
                media_type="MOVIES",
                title="Fixture",
                description=f"record {i}",
                extra_data={},
            )
            for i in range(4)
        ]
        db.add_all(items)
        await db.commit()

    async def submit(ix):
        async with factory() as db:
            changed = await queue_descriptions(db, items if ix % 2 else items[::-1])
            await db.commit()
            return changed

    counts = await asyncio.gather(*(submit(i) for i in range(16)))
    assert sum(counts) == 8 and counts.count(8) == 1
    sys.stdout.write(
        "OK 16 concurrent requests, 2 languages, 4 items, exactly 8 jobs\n"
    )

    async def consume():
        async with factory() as db:
            return await run_next(db)

    calls = Counter()
    blocked = asyncio.Event()
    release = asyncio.Event()

    async def inference(method, url, *, payload, **_kwargs):
        assert method == "POST"
        assert (
            "tools" not in payload
            and url == "https://model.invalid/v1/chat/completions"
        )
        request = json.loads(payload["messages"][1]["content"])
        assert set(request) == {"description", "target_language"}
        source, language = request["description"], request["target_language"]
        calls[source, language] += 1
        if sum(calls.values()) == 8:
            blocked.set()
        if source != "changed":
            await release.wait()
        text = f"result {language} {source}"
        return 200, {
            "choices": [{"message": {"content": json.dumps({"translation": text})}}]
        }

    with patch.object(assistant, "pinned_json", inference):
        workers = [asyncio.create_task(consume()) for _ in range(16)]
        async with asyncio.timeout(12):
            await blocked.wait()
            assert not await consume(), "an already leased job started again"
            assert all(i == 1 for i in calls.values())
            async with factory() as db:
                manual = await db.scalar(
                    select(Job)
                    .filter_by(item_guid=items[0].guid, language="de")
                    .with_for_update()
                )
                cancel(manual, manual=True)
                edit = await db.get(MediaItem, items[1].guid)
                edit.description = "changed"
                assert await queue_descriptions(db, [edit]) == 2
                protected = await db.get(MediaItem, items[2].guid)
                protected.extra_data = {"locked_fields": ["description"]}
                db.add(
                    Provider(
                        media_item_guid=items[3].guid,
                        language="fr",
                        description="provider",
                    )
                )
                await db.commit()
            release.set()
            assert sum(await asyncio.gather(*workers)) == 8
            async with factory() as db:
                alljobs = (await db.scalars(select(Job))).all()
                assert len(alljobs) == 8 and not any(j.lease for j in alljobs)
                assert Counter(j.state for j in alljobs) == Counter(
                    complete=2, queued=2, cancelled=4
                )
                assert all(not j.description for j in alljobs if j.state != "complete")
                assert not any(
                    j.description for j in alljobs if j.item_guid == items[1].guid
                )
            assert sum(await asyncio.gather(*(consume() for _ in range(8)))) == 2
            assert len(calls) == 10 and all(n == 1 for n in calls.values())
    async with factory() as db:
        texts = TranslationService(db)
        ids = [i.guid for i in items]
        fr = await texts.localized_fields(ids, "fr")
        de = await texts.localized_fields(ids, "de")
        assert fr[ids[3]]["description"] == "provider"
        assert de[ids[1]]["description"] == "result de changed"
        assert fr[ids[1]]["description"] == "result fr changed"
        assert ids[2] not in fr and ids[0] not in de
    sys.stdout.write(
        "OK shared leases, cancellation, concurrent source change, locks and provider precedence\n"
    )


if __name__ == "__main__":
    asyncio.run(run())
