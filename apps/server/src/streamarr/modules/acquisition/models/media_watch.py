import uuid
from datetime import UTC, datetime
from typing import Literal

from sqlalchemy import ForeignKey, func, types
from sqlalchemy.orm import Mapped, mapped_column

from streamarr.core.database import Base

WATCH_STATES = ("watching", "matched")
ACTIVE = ("pending", "approved", "queued", "waiting", *WATCH_STATES)


IssueReason = Literal[
    "wrong_content",
    "wrong_language",
    "bad_quality",
    "bad_audio",
    "broken_file",
    "subtitles",
    "other",
]


class _ReviewEntry(Base):
    """Common conversation fields, with no table or shared identity map."""

    __abstract__ = True
    __mapper_args__ = {"eager_defaults": True}
    guid: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_guid: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("user.guid", ondelete="CASCADE"), index=True
    )
    status: Mapped[str] = mapped_column(index=True)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        server_default=func.now(), onupdate=func.now()
    )


class ReviewThread(_ReviewEntry):
    __abstract__ = True
    media_item_guid: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("media_item.guid", ondelete="CASCADE"), index=True
    )
    thread: Mapped[list] = mapped_column(types.JSON, default=list)

    def note(self, actor: uuid.UUID | None, text: str) -> None:
        self.thread = [
            *(self.thread or []),
            {
                "at": datetime.now(UTC).isoformat(),
                "status": self.status,
                "text": text,
                "author": str(actor) if actor else None,
            },
        ]


class MediaRequest(ReviewThread):
    __tablename__ = "media_request"

    dispatch_id: Mapped[uuid.UUID | None]


class StreamAccessRequest(_ReviewEntry):
    """One stream or extra library time, independently of acquiring a title."""

    __tablename__ = "stream_access_request"

    media_item_guid: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("media_item.guid", ondelete="CASCADE"), index=True
    )
    library: Mapped[str | None]
    initial_seconds: Mapped[int | None]
    reason: Mapped[str]
    decided_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("user.guid", ondelete="SET NULL")
    )
    minutes: Mapped[int | None]
    expires_at: Mapped[datetime] = mapped_column(
        types.DateTime(timezone=True), index=True
    )
    started_at: Mapped[datetime | None] = mapped_column(types.DateTime(timezone=True))
    stream_ref: Mapped[str | None] = mapped_column(unique=True)
    session_id: Mapped[str | None] = mapped_column(index=True)
    device_guid: Mapped[uuid.UUID | None]


class MediaIssue(ReviewThread):
    __tablename__ = "media_issue"

    reason: Mapped[IssueReason] = mapped_column(types.String())
    automation_action: Mapped[str | None]
    automation_state: Mapped[str | None] = mapped_column(index=True)
    candidate_guid: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("media_release.guid", ondelete="SET NULL")
    )
    download_guid: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("download.guid", ondelete="SET NULL")
    )


class ArchivedFile(Base):
    __tablename__ = "archived_file"
    guid: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    media_item_guid: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("media_item.guid", ondelete="RESTRICT"), index=True
    )
    original: Mapped[str]
    stored: Mapped[str] = mapped_column(unique=True)
    metadata_snapshot: Mapped[dict] = mapped_column(types.JSON)
    # Regular upgrade archives have no deadline. Only verified optimization
    # backups carry a file identity and an explicit cleanup deadline.
    optimization: Mapped[dict | None] = mapped_column(types.JSON(none_as_null=True))
    restore_until: Mapped[datetime | None] = mapped_column(
        types.DateTime(timezone=True), index=True
    )
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
