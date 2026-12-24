import uuid
from datetime import datetime
from typing import Literal

from sqlalchemy import ForeignKey, UniqueConstraint, func, text, types
from sqlalchemy.orm import Mapped, mapped_column, relationship

from streamarr.core.database import Base

IssueReason = Literal[
    "wrong_content",
    "wrong_language",
    "bad_quality",
    "bad_audio",
    "broken_file",
    "subtitles",
    "other",
]


class MediaWatch(Base):
    """User watchlist entry — user wants to be notified when a media item becomes available."""

    __tablename__ = "media_watch"
    __table_args__ = (
        UniqueConstraint("user_guid", "media_item_guid", name="uq_media_watch_user_item"),
    )

    guid: Mapped[uuid.UUID] = mapped_column(
        types.Uuid,
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    created_at: Mapped[datetime | None] = mapped_column(server_default=func.now())

    user_guid: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("user.guid", ondelete="CASCADE"), index=True
    )
    media_item_guid: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("media_item.guid", ondelete="CASCADE"), index=True
    )

    user = relationship("User")
    media_item = relationship("MediaItem")


class ReviewThread(Base):
    """Common conversation fields, with no table or shared identity map."""

    __abstract__ = True
    __mapper_args__ = {"eager_defaults": True}
    guid: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_guid: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("user.guid", ondelete="CASCADE"), index=True
    )
    media_item_guid: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("media_item.guid", ondelete="CASCADE"), index=True
    )
    status: Mapped[str] = mapped_column(index=True)
    thread: Mapped[list] = mapped_column(types.JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        server_default=func.now(), onupdate=func.now()
    )


class MediaRequest(ReviewThread):
    __tablename__ = "media_request"

    dispatch_id: Mapped[uuid.UUID | None]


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
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
