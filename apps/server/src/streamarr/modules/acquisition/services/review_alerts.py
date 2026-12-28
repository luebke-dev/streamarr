"""Persist review notices in the inbox before waking their recipients' devices."""

import asyncio
import json
import logging
from collections.abc import Sequence
from uuid import UUID, uuid4

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.acquisition.models.media_watch import (
    MediaIssue,
    ReviewThread,
    StreamAccessRequest,
)
from streamarr.modules.gaming.services import game_push
from streamarr.modules.media.services.media_access import can_read_media
from streamarr.modules.notifications.models.notification import Notification
from streamarr.modules.notifications.services.notification import inbox_changed
from streamarr.modules.users.models.user import User
from streamarr.modules.users.services.permission import PermissionService

logger = logging.getLogger(__name__)
_ADMIN_TOPICS = {"admin_requests", "admin_issues"}
_TOPICS = {"requests", "issues"} | _ADMIN_TOPICS
_EVENTS = {
    "game_install": ("Spiel zur Installation bereit", "Game ready to install"),
    "game_review": ("Spielinstallation prüfen", "Review game setup"),
    "game_ready": ("Spielbereit", "Ready to play"),
    "pending": ("Eingegangen", "Received"),
    "approved": ("Freigegeben", "Approved"),
    "queued": ("Download beauftragt", "Download queued"),
    "waiting": ("Prüfung erforderlich", "Needs review"),
    "matched": ("Passender Indexer-Treffer", "Matching release found"),
    "available": ("Verfügbar", "Available"),
    "revoked": ("Freigabe zurückgezogen", "Access revoked"),
    "declined": ("Abgelehnt", "Declined"),
    "resolved": ("Erledigt", "Resolved"),
    "cancelled": ("Zurückgezogen", "Withdrawn"),
    "comment": ("Neue Antwort", "New reply"),
}


def _subject(
    topic: str,
    language: str,
    event: str,
    *,
    stream: bool = False,
    reason: str | None = None,
) -> str:
    de = language.lower().startswith("de")
    if event in ("game_install", "game_review", "game_ready"):
        return _EVENTS[event][0 if de else 1]
    if stream:
        if reason in ("outside_hours", "budget_exhausted"):
            if reason == "outside_hours":
                kind = "Zusätzliches Zeitfenster" if de else "Extra time window"
            else:
                kind = "Mehr Nutzungszeit" if de else "Extra library time"
            detail = _EVENTS["approved" if event == "active" else event]
            return f"{kind} · {detail[0 if de else 1]}"
        if topic == "admin_requests":
            return "Stream freigeben?" if de else "Approve a single stream?"
        action = _EVENTS.get(event, ("Aktualisiert", "Updated"))[0 if de else 1]
        return f"Stream · {action}"
    if topic == "admin_requests":
        return "Anfrage prüfen" if de else "Request needs review"
    if topic == "admin_issues":
        return "Problem prüfen" if de else "Issue needs review"
    topic_names = (
        ("Anfrage", "Request") if topic == "requests" else ("Problem", "Issue")
    )
    detail = _EVENTS.get(event, ("Aktualisiert", "Updated"))
    index = 0 if de else 1
    return f"{topic_names[index]} · {detail[index]}"


async def _wake(owner: UUID, notice_id: UUID) -> None:
    try:
        async with asyncio.timeout(3):
            await asyncio.gather(
                inbox_changed(owner),
                game_push.review_changed(str(owner), str(notice_id)),
            )
    except Exception:
        # The durable inbox still delivers the notice on reconnect.
        logger.warning("Review wake unavailable")


async def owner_can_read(
    db: AsyncSession, user_id: UUID, item, *, permanent_favorite: bool = False
) -> bool:
    """Recheck access after an asynchronous search, import or policy change."""
    user = await db.get(User, user_id, populate_existing=True)
    if not user or not user.is_active:
        return False
    permissions = await PermissionService(db).resolve_user_permissions(user.guid)
    return (
        not permanent_favorite or user.is_superuser or permissions.favorites_permanent
    ) and can_read_media(user, permissions, item)


async def commit_updates(
    db: AsyncSession,
    entries: Sequence[ReviewThread | StreamAccessRequest],
    title: str,
    *,
    needs_review: bool = False,
    event: str | None = None,
    notify_owners: bool = True,
) -> None:
    """One wake per recipient, even when several requests share a download."""
    if not entries:
        await db.commit()
        return
    owners = {e.user_guid for e in entries} if notify_owners else set()
    await commit_notices(
        db,
        owners,
        title,
        "issues" if isinstance(entries[0], MediaIssue) else "requests",
        event or entries[0].status,
        needs_review=needs_review,
        stream=isinstance(entries[0], StreamAccessRequest),
        reason=entries[0].reason
        if isinstance(entries[0], StreamAccessRequest)
        else None,
    )


async def commit_notices(
    db: AsyncSession,
    owners: set[UUID],
    title: str,
    section: str,
    event: str,
    *,
    needs_review: bool = False,
    stream: bool = False,
    reason: str | None = None,
) -> None:
    """Commit state and inbox notices together before waking the recipients."""
    personal = User.guid.in_(owners)
    target = or_(personal, User.is_superuser.is_(True)) if needs_review else personal
    recipients = await db.execute(
        select(User.guid, User.ui_language, User.locale, User.is_superuser).where(
            User.is_active.is_(True), target
        )
    )
    pending = []
    for owner, language, locale, admin in recipients:
        topic = "admin_" + section if admin and needs_review else section
        notice_id = uuid4()
        db.add(
            Notification(
                guid=notice_id,
                user_id=owner,
                subject=_subject(
                    topic,
                    language or locale or "",
                    event,
                    stream=stream,
                    reason=reason,
                ),
                message=title[:500],
                extra_data=json.dumps({"review": topic}),
                send_email=False,
            )
        )
        pending.append((owner, notice_id))
    await db.commit()
    await asyncio.gather(*(_wake(owner, notice_id) for owner, notice_id in pending))


async def pending_alerts(db: AsyncSession, user: User, token: str) -> list[dict]:
    """Only serve queued review alerts. Recheck admin rights at delivery."""
    ids = await game_push.pending_reviews(token)
    if not ids or not user.is_active:
        return []
    allowed = _TOPICS if user.is_superuser else _TOPICS - _ADMIN_TOPICS
    topics = {json.dumps({"review": topic}): topic for topic in allowed}
    notices = await db.scalars(
        select(Notification)
        .where(
            Notification.guid.in_([UUID(str(i)) for i in ids]),
            Notification.user_id == user.guid,
            Notification.read_at.is_(None),
            Notification.extra_data.in_(list(topics)),
        )
        .order_by(Notification.created_at, Notification.guid)
    )
    return [
        {
            "id": str(n.guid),
            "topic": topics[n.extra_data],
            "title": n.subject,
            "body": n.message,
        }
        for n in notices
        if n.extra_data and n.extra_data in topics
    ]
