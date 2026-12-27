"""A user can disconnect an individual installation without signing out other apps."""

import uuid
from datetime import UTC, datetime

from sqlalchemy import ForeignKey, String, types
from sqlalchemy.orm import Mapped, mapped_column

from streamarr.core.database import Base


class IntegrationGrant(Base):
    __tablename__ = "integration_grant"

    guid: Mapped[uuid.UUID] = mapped_column(
        types.Uuid, primary_key=True, default=uuid.uuid4
    )
    user_guid: Mapped[uuid.UUID] = mapped_column(
        types.Uuid, ForeignKey("user.guid", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(100))
    client_id: Mapped[str | None] = mapped_column(String(256))
    resource: Mapped[str] = mapped_column(String(1024))
    scopes: Mapped[list[str]] = mapped_column(types.JSON)
    access_hash: Mapped[str] = mapped_column(String(64), unique=True)
    refresh_hash: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(UTC))
    last_used_at: Mapped[datetime | None]
    access_expires_at: Mapped[datetime | None]
    expires_at: Mapped[datetime | None]
    revoked_at: Mapped[datetime | None]
