"""A local trailer belongs to its parent and is never a playable feature."""

import uuid
from datetime import datetime

from sqlalchemy import JSON, ForeignKey, func
from sqlalchemy.orm import Mapped, mapped_column

from streamarr.core.database import Base


class TrailerAsset(Base):
    __tablename__ = "trailer_asset"

    # The download GUID remains the file identity after queue history expires.
    guid: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    item_guid: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("media_item.guid", ondelete="CASCADE"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    imported_at: Mapped[datetime | None]
    source_id: Mapped[str]
    inspection: Mapped[dict] = mapped_column(JSON)
    variant: Mapped[dict] = mapped_column(JSON)
    slot: Mapped[str | None] = mapped_column(unique=True)
