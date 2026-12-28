"""Join completion deliveries to builds independently of the downloader's lifetime."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from streamarr.modules.acquisition.services.events import record
from streamarr.modules.acquisition.services.review_alerts import commit_notices
from streamarr.modules.gaming.models.installations import BuildReceipt, GameBuild
from streamarr.modules.media.models.media import MediaItem

from . import storage


def now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def identity(
    game: UUID,
    source: str,
    product: str,
    edition: str,
    release: str,
    components: list[str],
) -> str:
    """Store identifiers are opaque, including their case. Only the exact edition is reusable."""
    return storage.digest(
        [str(game), source, product, edition, "pc", release, sorted(set(components))]
    )


def history(db, job: GameBuild, decision: str, actor: UUID | None = None) -> None:
    record(
        db,
        job.game_guid,
        "installation",
        f"{decision} · {job.source_title}",
        details={
            "build": str(job.guid),
            "attempt": str(job.attempt),
            "source": job.source,
            "edition": job.edition,
            "release": job.release,
            "operator": str(actor) if actor else None,
        },
    )


async def _selection(db, game, product, release):
    """A later delivery has no component selection of its own.

    Reuse the administrator's choice only for this exact catalogue release.
    Never guess between different editions or component sets.
    """
    matches = (
        await db.execute(
            select(GameBuild.edition, GameBuild.components)
            .filter_by(
                game_guid=game,
                source="download",
                product=product,
                release=release,
                platform="pc",
            )
            .where(GameBuild.phase.notin_(["removed", "cancelled"]))
            .order_by(GameBuild.guid)
            .limit(2)
            .with_for_update()
        )
    ).all()
    if len(matches) > 1:
        raise storage.InstallError("ambiguous_package")
    return matches[0] if matches else ("Standard", [])


async def enqueue(
    db,
    game: UUID,
    *,
    title: str,
    source: str,
    product: str,
    edition: str,
    release: str,
    path: str,
    manifest: dict,
    components: list[str] | None = None,
    download=None,
    operator: UUID | None = None,
) -> tuple[GameBuild, bool]:
    """The unique index serializes independent requester and worker transactions."""
    selected = sorted(set(components or []))
    fingerprint = identity(game, source, product, edition, release, selected)
    if download is not None and (receipt := await db.get(BuildReceipt, download.guid)):
        existing = await db.get(GameBuild, receipt.build)
        if not existing or existing.game_guid != game:
            raise storage.InstallError("invalid_receipt")
        return existing, False
    values = {
        "guid": uuid4(),
        "attempt": uuid4(),
        "game_guid": game,
        "fingerprint": fingerprint,
        "source": source,
        "product": product,
        "edition": edition,
        "release": release,
        "components": selected,
        "source_title": title,
        "source_path": path,
        "manifest": manifest,
        "due_at": now() if download else None,
        "operator": operator,
    }
    created = await db.scalar(
        insert(GameBuild)
        .values(**values)
        .on_conflict_do_nothing(index_elements=["fingerprint"])
        .returning(GameBuild.guid)
    )
    job = (
        await db.scalars(
            select(GameBuild)
            .filter_by(fingerprint=fingerprint)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).one()
    if download is not None:
        await db.execute(
            insert(BuildReceipt)
            .values(
                download_guid=download.guid,
                build=job.guid,
                requester=download.user_guid,
            )
            .on_conflict_do_nothing(index_elements=["download_guid"])
        )
    if created:
        history(db, job, "Package received", operator)
    elif job.phase == "published" and download is not None:
        job.due_at = now()
    return job, bool(created)


async def receive(db, game, download, release) -> GameBuild:
    """Called under the original import row lock, before its receipt is cleared."""
    receipt = download.import_receipt
    if not receipt or not receipt.get("path"):
        raise storage.InstallError("invalid_receipt")
    path, manifest = await asyncio.to_thread(
        storage.inspect_package, Path(receipt["path"]), receipt.get("files") or None
    )
    edition, selection = await _selection(
        db, game.guid, str(game.guid), str(release.guid)
    )
    job, _ = await enqueue(
        db,
        game.guid,
        title=release.title,
        source="download",
        product=str(game.guid),
        edition=edition,
        components=selection,
        release=str(release.guid),
        path=path,
        manifest=manifest,
        download=download,
    )
    return job


async def notify_review(db, job: GameBuild, *, initial: bool = False) -> None:
    game = await db.get(MediaItem, job.game_guid)
    await commit_notices(
        db,
        set(),
        game.title,
        "requests",
        "game_install" if initial else "game_review",
        needs_review=True,
    )
