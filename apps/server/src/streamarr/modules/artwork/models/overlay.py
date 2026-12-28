import uuid
from datetime import UTC, datetime

from sqlalchemy import ForeignKey, Index, types
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from streamarr.core.database import Base
from streamarr.shared.enums import CaseInsensitiveStrEnum


class OverlayMediaScope(CaseInsensitiveStrEnum):
    MOVIE = "MOVIE"
    SHOW = "SHOW"
    BOTH = "BOTH"  # Existing shared movie and series designs.
    MUSIC = "MUSIC"
    GAME = "GAME"
    BOOK = "BOOK"
    AUDIOBOOK = "AUDIOBOOK"


class OverlayTarget(CaseInsensitiveStrEnum):
    POSTER = "POSTER"
    BACKDROP = "BACKDROP"


class OverlayTemplate(Base):
    __tablename__ = "overlay_template"
    __table_args__ = (
        Index(
            "uq_overlay_template_badge",
            "media_scope",
            "badge",
            "continue_card",
            unique=True,
        ),
    )

    guid: Mapped[uuid.UUID] = mapped_column(
        types.Uuid, primary_key=True, default=uuid.uuid4
    )
    created_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(UTC))
    updated_at: Mapped[datetime] = mapped_column(
        default=lambda: datetime.now(UTC), onupdate=lambda: datetime.now(UTC)
    )

    name: Mapped[str] = mapped_column(index=True)
    description: Mapped[str | None] = mapped_column()

    media_scope: Mapped[OverlayMediaScope] = mapped_column(
        default=OverlayMediaScope.BOTH, index=True
    )
    target: Mapped[OverlayTarget] = mapped_column(
        default=OverlayTarget.POSTER, index=True
    )

    # Dynamic, viewer-specific poster fields use the same template switches.
    # A null badge means this is an image template rendered by the worker.
    badge: Mapped[str | None] = mapped_column(types.String(24))
    continue_card: Mapped[bool] = mapped_column(default=False, server_default="false")

    # Settings belong only to the per-library live_preview switch.
    preview: Mapped[dict | None] = mapped_column(types.JSON(none_as_null=True))

    # Condition tree:
    # {"all": [{"field": "resolution.height", "op": "gte", "value": 2160}]}
    # An empty/null condition means "applies to every item".
    condition: Mapped[dict | None] = mapped_column(
        types.JSON().with_variant(JSONB, "postgresql"), default=None
    )
    # Render elements: ordered list of text/image elements with position & style.
    elements: Mapped[list] = mapped_column(
        types.JSON().with_variant(JSONB, "postgresql"), default=list
    )

    z_order: Mapped[int] = mapped_column(default=0, index=True)
    enabled: Mapped[bool] = mapped_column(default=True, index=True)
    is_system: Mapped[bool] = mapped_column(default=False, index=True)

    # Bumped whenever elements/condition/target change. Renderer hashes this
    # into source_hash so OverlayApplication rows invalidate automatically.
    version: Mapped[int] = mapped_column(default=1)

    applications = relationship(
        "OverlayApplication", back_populates="template", cascade="all, delete-orphan"
    )


class OverlayApplication(Base):
    __tablename__ = "overlay_application"

    media_item_guid: Mapped[uuid.UUID] = mapped_column(
        types.Uuid,
        ForeignKey("media_item.guid", ondelete="CASCADE"),
        primary_key=True,
    )
    template_guid: Mapped[uuid.UUID] = mapped_column(
        types.Uuid,
        ForeignKey("overlay_template.guid", ondelete="CASCADE"),
        primary_key=True,
    )
    target: Mapped[OverlayTarget] = mapped_column(primary_key=True)

    rendered_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(UTC))
    output_path: Mapped[str] = mapped_column()
    # sha256(original_path + sorted(template versions for this item)).
    source_hash: Mapped[str] = mapped_column(index=True)

    template = relationship("OverlayTemplate", back_populates="applications")

    __table_args__ = (
        Index(
            "ix_overlay_application_item_target", "media_item_guid", "target"
        ),
    )
