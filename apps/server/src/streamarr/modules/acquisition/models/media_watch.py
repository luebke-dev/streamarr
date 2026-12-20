import uuid
from datetime import datetime

from sqlalchemy import ForeignKey, UniqueConstraint, func, text, types
from sqlalchemy.orm import Mapped, mapped_column, relationship

from streamarr.core.database import Base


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


class MediaCase(Base):
    """Review thread attached to a title. Passive availability watches stay independent."""

    __tablename__ = "media_case"
    guid: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_guid: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("user.guid", ondelete="CASCADE"), index=True
    )
    media_item_guid: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("media_item.guid", ondelete="CASCADE"), index=True
    )
    kind: Mapped[str]
    status: Mapped[str] = mapped_column(index=True)
    dispatch_id: Mapped[uuid.UUID | None]
    quality: Mapped[str]
    thread: Mapped[list] = mapped_column(types.JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        server_default=func.now(), onupdate=func.now()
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
