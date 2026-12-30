"""Schedule missing descriptions in the same transaction as the catalog change."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Literal

from sqlalchemy import and_, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.infrastructure.messaging.redis_event import notify_metadata_updated
from streamarr.modules.automation.jobs.translation_wakeup import wake_after_commit
from streamarr.modules.automation.models.assistant import DescriptionJob as Job
from streamarr.modules.automation.services.assistant import (
    AssistantError,
    connection,
    get_settings,
    prompt_revision,
    revision,
)
from streamarr.modules.media.models.media import MediaItem
from streamarr.modules.media.services.metadata_fields import translation_key
from streamarr.modules.metadata.models.media_translation import (
    MediaItemTranslation as Provider,
)
from streamarr.shared.extra_data import load_json_object
from streamarr.shared.media_languages import metadata_language

MAX_ATTEMPTS = 3


def now():
    return datetime.now(UTC).replace(tzinfo=None)


def protected(extra: dict | None) -> bool:
    data = load_json_object(extra)
    if extra and not data:
        return True
    fields = data.get("locked_fields") or ()
    provenance = data.get("metadata_provenance") or {}
    manual = data.get("manual_metadata") or {}
    if (
        not isinstance(fields, (list, tuple, dict, set))
        or not isinstance(provenance, dict)
        or not isinstance(manual, dict)
    ):
        return True
    return (
        "description" in fields
        or provenance.get("description") in ("manual", "local")
        or "description" in manual
    )


def source_key(
    description: str | None, extra: dict | None, language: str
) -> str | None:
    if not description or not description.strip() or protected(extra):
        return None
    data = load_json_object(extra)
    if translation_key(language, "description") in (data.get("locked_fields") or ()):
        return None
    biography = load_json_object(data.get("artist_biography"))
    if (
        metadata_language(data.get("description_language") or biography.get("language"))
        == language
    ):
        return None
    return revision(description)


async def queue_descriptions(
    db: AsyncSession, items: list[MediaItem], *, regenerate: str | None = None
) -> int:
    """One durable row per target. Refreshes cannot requeue identical work or an admin cancellation."""
    await db.flush()
    targets = {
        i.guid: i for i in items if i.description and not protected(i.extra_data)
    }
    if not targets:
        return 0
    options = connection(await get_settings(db)).config.translation
    if not options.enabled:
        return 0
    if regenerate and regenerate not in options.languages:
        return 0
    languages = [regenerate] if regenerate else options.languages
    available = set(
        (
            await db.execute(
                select(Provider.media_item_guid, Provider.language).where(
                    Provider.media_item_guid.in_(targets),
                    Provider.language.in_(languages),
                    Provider.description.is_not(None),
                    func.trim(Provider.description) != "",
                )
            )
        ).all()
    )
    rows = []
    # Acquire unique-key locks in the same order during overlapping batch
    # imports, even when providers returned a different episode ordering.
    for guid in sorted(targets):
        item = targets[guid]
        for lang in sorted(languages):
            key = source_key(item.description, item.extra_data, lang)
            if not key or (item.guid, lang) in available:
                continue
            rows.append(
                {
                    "item_guid": item.guid,
                    "language": lang,
                    "source_revision": key,
                    "model": options.model,
                    "prompt_revision": prompt_revision(options),
                    "state": "queued",
                    "attempts": 0,
                    "due_at": now(),
                }
            )
    changed = 0
    for start in range(0, len(rows), 200):
        query = insert(Job).values(rows[start : start + 200])
        new = query.excluded
        stmt = query.on_conflict_do_update(
            index_elements=[Job.item_guid, Job.language],
            set_={
                "source_revision": new.source_revision,
                "model": new.model,
                "prompt_revision": new.prompt_revision,
                "state": new.state,
                "attempts": 0,
                "due_at": new.due_at,
                "lease": None,
                "error": None,
                "description": None,
            },
            where=(
                (Job.source_revision != new.source_revision)
                | (
                    (Job.state == "cancelled")
                    & (Job.error == "translation_unavailable")
                )
            )
            if not regenerate
            else (
                Job.state.not_in(["queued", "running"])
                | (Job.source_revision != new.source_revision)
            ),
        ).returning(Job.guid)
        changed += len((await db.scalars(stmt)).all())
    if changed:
        wake_after_commit(db)
    return changed


async def translation_status(
    db: AsyncSession, item_guid: uuid.UUID
) -> Literal["pending", "failed"] | None:
    """Only outstanding translations of this title's current source delay a refresh."""
    jobs = await db.execute(
        select(
            Job.language,
            Job.source_revision,
            Job.state,
            MediaItem.description,
            MediaItem.extra_data,
        )
        .join(MediaItem, MediaItem.guid == Job.item_guid)
        .outerjoin(
            Provider,
            and_(
                Provider.media_item_guid == Job.item_guid,
                Provider.language == Job.language,
            ),
        )
        .where(
            Job.item_guid == item_guid,
            Job.state != "complete",
            func.trim(func.coalesce(Provider.description, "")) == "",
        )
    )
    failed = set()
    for row in jobs:
        if row.source_revision != source_key(
            row.description, row.extra_data, row.language
        ):
            continue
        if row.state in {"queued", "running"}:
            return "pending"
        failed.add(row.language)
    if failed:
        options = connection(await get_settings(db)).config.translation
        if options.enabled and failed.intersection(options.languages):
            return "failed"
    return None


async def notify_refresh_result(db: AsyncSession, item_guid: uuid.UUID) -> None:
    """The last language to settle owns the completion event, including after a retry."""
    status = await translation_status(db, item_guid)
    if status != "pending":
        await notify_metadata_updated(
            item_guid, success=status is None, translation_failed=status == "failed"
        )


async def _source(db: AsyncSession, job: Job) -> str | None:
    row = (
        await db.execute(
            select(MediaItem.description, MediaItem.extra_data).where(
                MediaItem.guid == job.item_guid
            )
        )
    ).one_or_none()
    if (
        not row
        or source_key(row.description, row.extra_data, job.language)
        != job.source_revision
    ):
        return None
    available = await db.scalar(
        select(Provider.description).where(
            Provider.media_item_guid == job.item_guid, Provider.language == job.language
        )
    )
    return None if available and available.strip() else row.description


def cancel(job: Job, *, manual=False):
    """Only an explicit cancellation should survive the next eligible refresh."""
    job.lease = None
    job.state = "cancelled"
    job.error = None if manual else "translation_unavailable"


async def run_next(db: AsyncSession) -> bool:
    """Lease one due item, release SQL locks during inference and discard all superseded responses."""
    job = await db.scalar(
        select(Job)
        .where(Job.state.in_(["queued", "running"]), Job.due_at <= now())
        .order_by(Job.due_at, Job.guid)
        .limit(1)
        .with_for_update(skip_locked=True)
        .execution_options(populate_existing=True)
    )
    if job is None:
        await db.commit()
        return False
    item_guid = job.item_guid
    service = connection(await get_settings(db))
    options = service.config.translation
    text = await _source(db, job)
    if not text or not options.enabled or job.language not in options.languages:
        cancel(job)
        await db.commit()
        await notify_refresh_result(db, item_guid)
        return True
    if job.attempts >= MAX_ATTEMPTS:
        job.state = "failed"
        job.error = "timeout"
        job.lease = None
        await db.commit()
        await notify_refresh_result(db, item_guid)
        return True
    token = uuid.uuid4()
    job.lease = token
    job.model = options.model
    job.prompt_revision = prompt_revision(options)
    job.attempts += 1
    job.state = "running"
    job.due_at = now() + timedelta(seconds=options.timeout_seconds + 20)
    job.error = None
    guid, language = job.guid, job.language
    await db.commit()

    error = None
    result = None
    try:
        result = await service.translate(text, language)
    except AssistantError as exc:
        error = exc
    job = await db.scalar(
        select(Job)
        .where(Job.guid == guid, Job.lease == token)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if job is not None:
        current = connection(await get_settings(db))
        job.lease = None
        if not await _source(db, job) or current.signature(
            "translation", language=language
        ) != service.signature("translation", language=language):
            cancel(job)
        elif error:
            job.error = error.code
            job.state = "failed"
            if error.temporary and job.attempts < MAX_ATTEMPTS:
                job.state = "queued"
                job.due_at = now() + timedelta(seconds=30 * 2**job.attempts)
        else:
            job.state = "complete"
            job.description = result
    settled = job is not None and job.state != "queued"
    await db.commit()
    if settled:
        await notify_refresh_result(db, item_guid)
    return True
