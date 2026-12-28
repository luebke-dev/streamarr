"""Installation queue and seat checks for tests.integration.postgres_queues."""

import asyncio
import sys
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from sqlalchemy import func, select

from streamarr.modules.gaming.models.installations import BuildReceipt, GameBuild
from streamarr.modules.gaming.services.installs import queue, worker
from streamarr.modules.media.models.media import MediaItem
from streamarr.modules.users.models.user import User


async def verify_installations(factory):
    game = uuid4()
    owners = [uuid4() for _ in range(3)]
    async with factory() as db:
        if await db.scalar(select(User.guid).limit(1)) or await db.scalar(
            select(MediaItem.guid).limit(1)
        ):
            raise ValueError("Expecting an empty test database")
        db.add(MediaItem(guid=game, media_type="GAMES", title="Fixture", extra_data={}))
        for i, k in enumerate(owners):
            db.add(
                User(
                    guid=k,
                    email=f"fixture-{i}@example.invalid",
                    first_name="Fixture",
                    last_name=f"{i}",
                )
            )
        await db.commit()
    downloads = [
        SimpleNamespace(guid=uuid4(), user_guid=owners[i % 3]) for i in range(24)
    ]

    async def submit(download):
        async with factory() as db:
            job, created = await queue.enqueue(
                db,
                game,
                title="Synthetic package",
                source="download",
                product=str(game),
                edition="Standard",
                release="sample-v1",
                path="/fixture",
                manifest={},
                download=download,
            )
            await db.commit()
            return job.guid, created

    submissions = await asyncio.gather(*(submit(d) for d in downloads + downloads[:8]))
    ids = {s[0] for s in submissions}
    assert len(ids) == 1 and sum(s[1] for s in submissions) == 1
    async with factory() as db:
        assert await db.scalar(select(func.count(GameBuild.guid))) == 1
        assert await db.scalar(select(func.count(BuildReceipt.download_guid))) == 24
        assert set(await db.scalars(select(BuildReceipt.requester))) == set(owners)

    async def work():
        async with factory() as db:
            return await worker.work_once(db)

    with patch.object(queue, "notify_review") as review:
        processed = await asyncio.gather(*[work() for _ in range(12)])
        assert review.await_count == sum(p is not None for p in processed) == 1
    sys.stdout.write(
        "OK submissions=32 receipts=24 users=3 jobs=1 workers=12 notices=1\n"
    )
    await check_seats(factory, game, owners, next(iter(ids)))
    await check_attach(factory, game, owners[0], next(iter(ids)))


async def check_seats(factory, game, owners, build):
    from fastapi import HTTPException

    from streamarr.modules.gaming.models.installations import BuildSeat
    from streamarr.modules.gaming.services.installs import access

    async with factory() as db:
        item = await db.get(MediaItem, game)
        job = await db.get(GameBuild, build)
        job.profile = {"profile": "linux", "managed_build": str(build)}
        job.phase = "published"
        job.evidence = {"version": {"stamp": "0" * 64}}
        job.plan = {"runner_pin": "sha256:" + "a" * 64, "sharing": {"seats": 2}}
        item.extra_data = {"coordinator": job.profile}
        await db.commit()

    async def play(index):
        async with factory() as db:
            user = await db.get(User, owners[index % 3])
            title = await db.get(MediaItem, game)
            try:
                seat, _ = await access.reserve(
                    db, title, build, user, None, guest=False
                )
            except HTTPException as error:
                assert error.detail == "no_build_seat"
                return False
            await access.attach(db, seat, str(index).zfill(16))
            return True

    with patch.object(access, "authorized"):
        assert sum(await asyncio.gather(*[play(i) for i in range(24)])) == 2
        async with factory() as db:
            assert await db.scalar(select(func.count(BuildSeat.guid))) == 2
            seat = await db.scalar(select(BuildSeat))
            await access.release(db, seat.session_id)
            await db.commit()
        assert sum(await asyncio.gather(*[play(i) for i in range(30, 42)])) == 1
    sys.stdout.write(
        "OK 24 parallel starts: occupied=2, 1 exit, 12 parallel retries: admitted=1\n"
    )


async def check_attach(factory, game, owner, build):
    """Docker starts the game just before the API can attach its session ID."""
    from streamarr.modules.gaming.models.installations import BuildSeat
    from streamarr.modules.gaming.services.installs import access

    async with factory() as launch:
        user = await launch.get(User, owner)
        job = await launch.get(GameBuild, build)
        title = await launch.get(MediaItem, game)
        old = await launch.scalar(select(BuildSeat))
        await access.release(launch, old.session_id)
        with patch.object(access, "authorized"):
            seat, _ = await access.reserve(
                launch, title, build, user, None, guest=False
            )
        sid = "a" * 16
        rows = [
            {
                "runner_id": "default",
                "session_id": sid,
                "user_id": str(owner),
                "build_attempt": str(job.attempt),
            }
        ]
        with patch.object(
            access.coordinator,
            "installation_snapshots",
            return_value=(rows, {"default"}, set()),
        ):
            async with factory() as worker:
                await access.reconcile(worker)
                await worker.commit()
            assert await access.reserved(launch, job) == 2, (
                "one session consumed two seats"
            )
            await access.attach(launch, seat, sid)
            async with factory() as worker:
                await access.reconcile(worker)
                await worker.commit()
            assert (
                await launch.scalar(select(BuildSeat.guid).filter_by(session_id=sid))
                == seat.guid
            )
            assert await access.reserved(launch, job) == 2
    sys.stdout.write("OK Docker visible before API attachment: no double reservation\n")
