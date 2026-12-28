"""Only time intervals for accounts with a budget, independent of title history."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from streamarr.core.database import Base


class LibraryUsage(Base):
    __tablename__ = "library_usage"
    __table_args__ = (
        CheckConstraint("ended_at >= started_at", name="usage_interval_order"),
    )

    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("user.guid", ondelete="CASCADE"), primary_key=True
    )
    library: Mapped[str] = mapped_column(String(16), primary_key=True)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), primary_key=True
    )
    ended_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
