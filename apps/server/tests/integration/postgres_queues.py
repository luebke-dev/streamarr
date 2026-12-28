"""Opt-in concurrency checks for migrated PostgreSQL using disposable test data.

Run via python -m tests.integration.postgres_queues. A regular application
database is never a fallback for PYTEST_INSTALLATION_DATABASE_URL.
"""

import asyncio
import json
import os
import sys
from collections import Counter
from unittest.mock import patch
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
    finally:
        await engine.dispose()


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
