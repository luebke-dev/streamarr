"""File-specific cleanup requests and durable analysis after removing a source."""

import uuid
from datetime import datetime

from sqlalchemy import JSON, DateTime, ForeignKey, Index
from sqlalchemy.orm import Mapped, mapped_column

from streamarr.core.database import Base


class FileRetention(Base):
    __tablename__ = "file_retention"

    # A missing source must no longer appear in MediaFile queries. This record
    # deliberately outlives that row, but not its enclosing catalogue entry.
    file_guid: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    media_item_guid: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("media_item.guid", ondelete="CASCADE"), index=True
    )
    library_guid: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("libraries.guid", ondelete="SET NULL")
    )
    file_path: Mapped[str] = mapped_column(index=True)
    marked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    removed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    identity: Mapped[dict] = mapped_column(JSON)
    trickplay_key: Mapped[str | None]
    metadata_snapshot: Mapped[dict] = mapped_column(JSON)

    __table_args__ = (
        Index("ix_file_retention_due", "library_guid", "removed_at", "marked_at"),
    )
