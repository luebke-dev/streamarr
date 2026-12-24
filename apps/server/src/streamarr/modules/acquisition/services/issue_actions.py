"""Opt-in actions for newly reported playback problems."""

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from typing import Literal, get_args
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.acquisition.models.media_watch import IssueReason, MediaIssue
from streamarr.modules.acquisition.parsers.release_parser import ReleaseParser
from streamarr.modules.acquisition.services.auto_download import AutoDownloadService
from streamarr.modules.acquisition.services.review_alerts import commit_updates
from streamarr.modules.downloads.models.downloads import Download, DownloadStatus
from streamarr.modules.downloads.queries import has_active_download
from streamarr.modules.media.models.media import (
    MediaFile,
    MediaItem,
    MediaRelease,
    MediaType,
)
from streamarr.modules.media.services.media_access import can_read_media
from streamarr.modules.settings.models.setting import Setting
from streamarr.modules.users.models.user import User
from streamarr.modules.users.services.permission import PermissionService

logger = logging.getLogger(__name__)
KEY = "automation.issue_actions"
Action = Literal["manual", "search", "download"]


class IssuePolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")
    actions: dict[IssueReason, Action] = Field(default_factory=dict)


async def policy(db: AsyncSession) -> IssuePolicy:
    # Resolve at the point of use. Even a worker that missed a settings cache
    # invalidation must stop when an administrator disables the action.
    raw = await db.scalar(select(Setting.value).filter_by(key=KEY))
    valid = IssuePolicy.model_validate(raw if isinstance(raw, dict) else {})
    return IssuePolicy(
        actions={k: valid.actions.get(k, "manual") for k in get_args(IssueReason)}
    )


async def accept(db: AsyncSession, issue: MediaIssue, item: MediaItem) -> None:
    action = (await policy(db)).actions.get(issue.reason, "manual")
    if action == "manual" or item.media_type not in (
        MediaType.MOVIES,
        MediaType.EPISODES,
    ):
        await commit_updates(db, [issue], item.title, needs_review=True)
        return
    issue.automation_action = action
    issue.automation_state = "scheduled"
    await commit_updates(db, [issue], item.title)
    await dispatch(issue.guid)


async def dispatch(guid: UUID) -> None:
    from streamarr.modules.acquisition.tasks import process_issue

    try:
        await process_issue.kiq(str(guid))
    except Exception:
        # The scheduled state survives a broker outage.
        logger.warning("Issue action deferred until reconciliation")


async def _locked(db: AsyncSession, guid: UUID, state: str) -> MediaIssue | None:
    return await db.scalar(
        select(MediaIssue)
        .filter_by(guid=guid, status="pending", automation_state=state)
        .with_for_update(skip_locked=True)
        .execution_options(populate_existing=True)
    )


async def _allowed(db: AsyncSession, issue: MediaIssue, item: MediaItem) -> bool:
    # A rule change must never promote an existing search to a download.
    if issue.automation_action not in ("search", "download"):
        return False
    if (await policy(db)).actions.get(issue.reason) != issue.automation_action:
        return False
    user = await db.get(User, issue.user_guid, populate_existing=True)
    if not user or not user.is_active:
        return False
    permissions = await PermissionService(db).resolve_user_permissions(user.guid)
    return can_read_media(user, permissions, item)


async def _sources(db: AsyncSession, item_id: UUID) -> frozenset[str]:
    """Fail closed if we cannot distinguish the current files from a new release."""
    sources = (
        await db.scalars(
            select(MediaRelease.title)
            .select_from(MediaFile)
            .outerjoin(MediaRelease, MediaFile.source_release_guid == MediaRelease.guid)
            .where(MediaFile.media_item_guid == item_id)
        )
    ).all()
    if not sources or not all(sources):
        return frozenset()
    keys = frozenset(ReleaseParser.normalize_title(title) for title in sources)
    return keys if "" not in keys else frozenset()


async def _review(db: AsyncSession, issue: MediaIssue, state: str) -> None:
    item = await db.get(MediaItem, issue.media_item_guid)
    if item is None:
        return
    issue.automation_state = state
    await commit_updates(
        db, [issue], item.title, needs_review=True, notify_owners=False
    )


async def _run(db: AsyncSession, guid: UUID, issue: MediaIssue) -> None:
    service = AutoDownloadService(db)
    item = await service.load_media_item(str(issue.media_item_guid))
    if item is None:
        return
    if not await _allowed(db, issue, item):
        await _review(db, issue, "manual")
        return
    exclude = await _sources(db, item.guid)
    if not exclude:
        await _review(db, issue, "unknown_source")
        return
    # Search may commit. Never hold a row lock across an indexer round trip.
    plan = await service.plan_release(
        item, str(issue.user_guid), excluded_titles=exclude
    )
    current = await _locked(db, guid, "working")
    if current is None:
        return
    if plan is None:
        await _review(db, current, "no_match")
        return
    item = plan.item
    await db.refresh(
        item, with_for_update=True, attribute_names=["title", "media_type", "min_age"]
    )
    if (
        not await _allowed(db, current, item)
        or await _sources(db, item.guid) != exclude
    ):
        await _review(db, current, "manual")
        return
    current.candidate_guid = plan.release.guid
    if current.automation_action == "search":
        await _review(db, current, "found")
        return
    if await has_active_download(db, item.guid, include_importing=True):
        await _review(db, current, "active")
        return
    # Additional version only. No replacement flag, no file removal and no blacklist.
    job = await service.queue_plan(
        plan, str(current.user_guid), backfill=True, issue=current
    )
    if job is None:
        await _review(db, current, "failed")


async def run(db: AsyncSession, guid: UUID) -> None:
    issue = await _locked(db, guid, "scheduled")
    if issue is None:
        return
    issue.automation_state = "working"
    await db.commit()
    try:
        async with asyncio.timeout(180):
            await _run(db, guid, issue)
    except Exception:
        await db.rollback()
        logger.exception("Could not run playback issue action")
        # A broker failure may follow a committed download. Never submit twice.
        pending = await _locked(db, guid, "working")
        if pending:
            await _review(db, pending, "failed")


async def reconcile(db: AsyncSession) -> None:
    """Retry unpublished tasks and surface interrupted or completed actions for review."""
    stale = datetime.now(UTC) - timedelta(minutes=5)
    pending = await db.scalars(
        select(MediaIssue.guid)
        .where(
            MediaIssue.status == "pending", MediaIssue.automation_state == "scheduled"
        )
        .order_by(MediaIssue.updated_at, MediaIssue.guid)
        .limit(25)
    )
    for guid in pending:
        await dispatch(guid)

    done = await db.execute(
        select(MediaIssue.guid, MediaIssue.automation_state)
        .outerjoin(Download, Download.guid == MediaIssue.download_guid)
        .where(
            MediaIssue.status == "pending",
            or_(
                and_(
                    MediaIssue.automation_state == "working",
                    MediaIssue.updated_at < stale,
                ),
                and_(
                    MediaIssue.automation_state == "downloading",
                    or_(
                        Download.guid.is_(None),
                        Download.status.in_(DownloadStatus.TERMINAL),
                    ),
                ),
            ),
        )
        .limit(25)
    )
    for guid, state in done.all():
        issue = await _locked(db, guid, state)
        if issue:
            job = (
                await db.get(Download, issue.download_guid)
                if issue.download_guid
                else None
            )
            success = job and job.status == DownloadStatus.IMPORTED
            await _review(db, issue, "imported" if success else "failed")
