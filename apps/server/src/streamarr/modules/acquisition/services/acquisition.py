"""Manage the lifecycle of media requests and reported issues."""

import logging
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.infrastructure.messaging.broker import worker_task
from streamarr.modules.acquisition.models.media_watch import (
    ACTIVE,
    WATCH_STATES,
    MediaIssue,
    MediaRequest,
    ReviewThread,
)
from streamarr.modules.acquisition.services.events import record
from streamarr.modules.acquisition.services.policy import (
    Policy,
    category,
    instant,
    policy,
)
from streamarr.modules.acquisition.services.review_alerts import (
    commit_updates,
    owner_can_read,
)
from streamarr.modules.media.models.media import MediaItem
from streamarr.modules.playback.services.source_selection import local_source
from streamarr.modules.users.models.group import UserGroupLink
from streamarr.modules.users.models.user import User

logger = logging.getLogger(__name__)


def _validate_target(item):
    if item.media_type.value in ("SHOWS", "SEASONS", "ARTISTS", "ALBUMS"):
        raise HTTPException(422, "Select a playable title")


async def _validate_request(db, item):
    _validate_target(item)
    if await instant(db, item) or category(item) not in (
        "MOVIES",
        "SHOWS",
        "MUSIC",
        "BOOKS",
        "GAMES",
    ):
        raise HTTPException(409, "Instant Download")
    if await local_source(db, item.guid):
        raise HTTPException(409, "Already available")


def _request_limit(cfg: Policy, user_id: UUID, groups: set[UUID], library: str) -> int:
    if library not in ("MOVIES", "SHOWS"):
        return 0
    # Personal quotas take precedence. Within one tier zero means unlimited.
    for subjects in ({user_id}, groups):
        values = [
            q.movies if library == "MOVIES" else q.episodes
            for q in cfg.quotas
            if q.subject in subjects
        ]
        if values:
            return 0 if 0 in values else max(values)
    return cfg.movie_limit if library == "MOVIES" else cfg.show_limit


async def _request_status(db, user, item):
    status = "pending"
    cfg = await policy(db)
    groups = set(
        await db.scalars(select(UserGroupLink.group_id).filter_by(user_id=user.guid))
    )
    if user.is_superuser or groups.intersection(cfg.approve_groups):
        status = "approved"
    limit = _request_limit(cfg, user.guid, groups, category(item))
    if limit and not user.is_superuser:
        count = await db.scalar(
            select(func.count())
            .select_from(MediaRequest)
            .join(MediaItem, MediaItem.guid == MediaRequest.media_item_guid)
            .where(
                MediaRequest.user_guid == user.guid,
                MediaRequest.created_at >= datetime.now(UTC) - timedelta(days=cfg.days),
                MediaRequest.status.notin_(("declined", "cancelled")),
                MediaItem.media_type == item.media_type,
            )
        )
        if count >= limit:
            raise HTTPException(429, "Request quota reached")
    return status


async def _open_thread(db, user, item, model, **fields):
    # Serialize quota and duplicate checks for this user, including retries.
    await db.scalar(select(User.guid).where(User.guid == user.guid).with_for_update())
    return await db.scalar(
        select(model)
        .filter_by(user_guid=user.guid, media_item_guid=item.guid, **fields)
        .where(model.status.in_(ACTIVE))
        .order_by(model.created_at.desc(), model.guid)
        .limit(1)
        .with_for_update()
    )


async def submit_request(db, user, item, text):
    await _validate_request(db, item)
    existing = await _open_thread(db, user, item, MediaRequest)
    if existing and existing.status not in WATCH_STATES:
        return existing
    if existing:
        existing.status = "cancelled"
        existing.note(user.guid, "")
        await db.flush()
    request = MediaRequest(
        media_item_guid=item.guid,
        user_guid=user.guid,
        status=await _request_status(db, user, item),
    )
    _record_thread(db, user, item, request, text, "request")
    if request.status == "approved":
        await enqueue(db, request)
    else:
        await commit_updates(db, [request], item.title, needs_review=True)
    return request


async def set_watch(db, user, item, enabled: bool):
    """Notification requests follow the normal quota and inbox, never the download queue."""
    existing = await _open_thread(db, user, item, MediaRequest)
    if existing:
        if existing.status not in WATCH_STATES:
            raise HTTPException(409, "Already requested")
        if not enabled:
            await transition(db, existing, item, user.guid, "cancel", "")
        return {"is_watched": enabled, "request_guid": existing.guid}
    if not enabled:
        return {"is_watched": False}
    if not category(item):
        raise HTTPException(422, "Unsupported media type")
    if await local_source(db, item.guid):
        raise HTTPException(409, "Already available")
    await _request_status(db, user, item)
    entry = MediaRequest(
        media_item_guid=item.guid, user_guid=user.guid, status="watching"
    )
    _record_thread(db, user, item, entry, "", "watch")
    await db.commit()
    # A search could have finished between the availability check and the click.
    from streamarr.modules.acquisition.services.availability_requests import (
        notify_matches,
    )

    await notify_matches(db, item.guid)
    return {"is_watched": True, "request_guid": entry.guid}


async def submit_issue(db, user, item, reason, text):
    _validate_target(item)
    existing = await _open_thread(db, user, item, MediaIssue, reason=reason)
    if existing:
        if text.strip() and (
            not existing.thread or text != existing.thread[-1]["text"]
        ):
            existing.note(user.guid, text)
            await commit_updates(
                db, [existing], item.title, needs_review=True, notify_owners=False
            )
        return existing
    issue = MediaIssue(
        media_item_guid=item.guid,
        user_guid=user.guid,
        reason=reason,
        status="pending",
    )
    _record_thread(db, user, item, issue, text, reason)
    from streamarr.modules.acquisition.services.issue_actions import accept

    await accept(db, issue, item)
    return issue


def _record_thread(db, user, item, case, text, kind):
    case.note(user.guid, text)
    db.add(case)
    record(db, item.guid, kind, kind + " · " + case.status)


async def enqueue(db, case):
    # The approved case is the durable outbox entry. A crash before dispatch
    # or a broker outage leaves it eligible for the scheduled dispatcher.
    await db.commit()
    await dispatch_approved(db, case.guid)


async def dispatch_approved(db, guid):
    case = await db.scalar(
        select(MediaRequest)
        .filter_by(guid=guid, status="approved")
        .with_for_update(skip_locked=True)
        .execution_options(populate_existing=True)
    )
    if case is None:
        return False
    item = await db.get(MediaItem, case.media_item_guid)
    # Keep the row locked through publish. The worker takes the same lock,
    # so it cannot consume a message before the queued transition commits.
    dispatch_id = str(uuid4())
    try:
        await worker_task("acquire_request").kiq(str(case.guid), dispatch_id)
    except Exception:
        logger.exception("Broker unavailable for request %s; retrying later", guid)
        case.updated_at = datetime.now(UTC)
        await db.commit()
        return False
    case.status = "queued"
    case.note(None, "")
    case.dispatch_id = UUID(dispatch_id)
    await commit_updates(db, [case], item.title)
    return True


async def retry_approved(db):
    ids = list(
        await db.scalars(
            select(MediaRequest.guid)
            .filter_by(status="approved")
            .order_by(MediaRequest.updated_at, MediaRequest.guid)
            .limit(25)
        )
    )
    count = 0
    for guid in ids:
        count += await dispatch_approved(db, guid)
    return count


async def complete(db, item_id):
    item = await db.get(MediaItem, item_id)
    if not item:
        return
    if item.media_type == "GAMES":
        from streamarr.modules.gaming.services.container_profiles import (
            available_platforms,
            configured_game_start,
        )

        if not configured_game_start(item) and not any(
            row["downloaded"] and row["can_launch"]
            for row in await available_platforms(db, item)
        ):
            return
        from streamarr.modules.gaming.services.installs.access import reference

        if reference(item):
            # Per-player entitlements are checked by the publication service.
            return
    elif not await local_source(db, item.guid):
        return
    from streamarr.modules.acquisition.services.availability_requests import (
        relevant_requests,
    )

    requests = await relevant_requests(db, item, released=False)
    recipients = []
    for case in requests:
        case.status = "available"
        case.note(None, "")
        if await owner_can_read(db, case.user_guid, item):
            recipients.append(case)
    await commit_updates(db, recipients, item.title)


async def reconcile_imports(db: AsyncSession) -> None:
    """Pick up local scans or imports that completed without an item callback."""
    from streamarr.modules.media.models.media import MediaFile
    from streamarr.modules.playback.services.source_selection import (
        available_local_items,
    )

    # Start with open requests. Do not stat the entire library each minute.
    pending = select(MediaRequest.media_item_guid).where(
        MediaRequest.status.in_(ACTIVE)
    )
    rows = await db.scalars(
        select(MediaFile.media_item_guid)
        .where(MediaFile.media_item_guid.in_(pending))
        .distinct()
    )
    for item_id in await available_local_items(db, rows):
        await complete(db, item_id)


async def failed(db, guid):
    item = await db.get(MediaItem, guid)
    if not item:
        return
    record(db, guid, "failure", "Download failed")
    requests = (
        await db.scalars(
            select(MediaRequest)
            .filter_by(media_item_guid=guid, status="queued")
            .with_for_update()
        )
    ).all()
    for case in requests:
        case.status = "waiting"
        case.note(None, "Download failed")
    if requests:
        # One failed download can hold several requests for the same title.
        await commit_updates(db, requests, item.title, needs_review=True)


def _validate_transition(
    case: ReviewThread, actor_guid: UUID, action: str, text: str
) -> None:
    if action not in {"approve", "decline", "cancel", "resolve", "comment"}:
        raise HTTPException(422)
    if isinstance(case, MediaRequest) and case.status in WATCH_STATES:
        if action != "cancel" or actor_guid != case.user_guid:
            raise HTTPException(409, "Personal availability request")
    elif case.status not in ("pending", "waiting"):
        raise HTTPException(409)
    if action in ("approve", "decline") and not isinstance(case, MediaRequest):
        raise HTTPException(422)
    if action == "resolve" and not isinstance(case, MediaIssue):
        raise HTTPException(422)
    if action == "comment" and not text.strip():
        raise HTTPException(422)


async def transition(
    db, case: ReviewThread, item: MediaItem, actor_guid: UUID, action: str, text: str
):
    """Apply a validated action on a locked thread after the API authorizes the actor."""
    _validate_transition(case, actor_guid, action, text)

    case.status = {
        "approve": "approved",
        "decline": "declined",
        "cancel": "cancelled",
        "resolve": "resolved",
    }.get(action, case.status)
    if (
        isinstance(case, MediaIssue)
        and action in ("cancel", "resolve")
        and case.automation_state in ("scheduled", "working")
    ):
        case.automation_state = None
    case.note(actor_guid, text)
    if action == "approve":
        await enqueue(db, case)
    elif action == "comment" and actor_guid == case.user_guid:
        await commit_updates(
            db, [case], item.title, needs_review=True, notify_owners=False
        )
    else:
        await commit_updates(
            db, [case], item.title, event="comment" if action == "comment" else None
        )
