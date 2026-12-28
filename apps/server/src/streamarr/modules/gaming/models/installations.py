"""Store observations, installations and live leases have distinct lifetimes."""

import uuid
from datetime import datetime

from sqlalchemy import JSON, ForeignKey, Index, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from streamarr.core.database import Base


class StoreLibrary(Base):
    """Private, explicitly requested observations. Never authority to start a title."""

    __tablename__ = "store_library"
    owner: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("user.guid", ondelete="CASCADE"), primary_key=True
    )
    store: Mapped[str] = mapped_column(String(16), primary_key=True)
    binding: Mapped[uuid.UUID] = mapped_column()
    steam_account: Mapped[uuid.UUID | None]
    sync_id: Mapped[uuid.UUID] = mapped_column(default=uuid.uuid4)
    share_with_admin: Mapped[bool] = mapped_column(default=False)
    host: Mapped[str] = mapped_column(String(64), default="")
    status: Mapped[str] = mapped_column(String(24), default="pending")
    requested_at: Mapped[datetime] = mapped_column(server_default=func.now())
    refreshed_at: Mapped[datetime | None]
    games: Mapped[list[dict]] = mapped_column(JSON, default=list)
    # Reconnecting the same store must never revive an old tab's consent.
    version: Mapped[uuid.UUID] = mapped_column()
    __mapper_args__ = {
        "version_id_col": version,
        "version_id_generator": lambda _: uuid.uuid4(),
    }


class GameBuild(Base):
    """One immutable published tree per compatible build. Pending attempts never displace it."""

    __tablename__ = "game_build"
    __table_args__ = (
        Index("ix_build_store", "source", "product"),
        Index("ix_build_ready", "phase", "due_at"),
    )
    guid: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    game_guid: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("media_item.guid", ondelete="RESTRICT"), index=True
    )
    # Release the unique key only after cleanup. Old receipts keep referring to this row.
    fingerprint: Mapped[str | None] = mapped_column(String(64), unique=True)
    source: Mapped[str] = mapped_column(String(16))
    product: Mapped[str] = mapped_column(String(128))
    edition: Mapped[str] = mapped_column(String(100))
    platform: Mapped[str] = mapped_column(String(20), default="pc")
    release: Mapped[str] = mapped_column(String(160))
    components: Mapped[list[str]] = mapped_column(JSON, default=list)
    host: Mapped[str] = mapped_column(String(64), default="default")
    source_path: Mapped[str] = mapped_column(Text)
    source_title: Mapped[str] = mapped_column(Text)
    manifest: Mapped[dict] = mapped_column(JSON)
    attempt: Mapped[uuid.UUID] = mapped_column(default=uuid.uuid4, unique=True)
    phase: Mapped[str] = mapped_column(String(32), default="waiting")
    reason: Mapped[str | None] = mapped_column(String(64))
    plan: Mapped[dict] = mapped_column(JSON, default=dict)
    profile: Mapped[dict] = mapped_column(JSON, default=dict)
    evidence: Mapped[dict] = mapped_column(JSON, default=dict)
    agent: Mapped[dict] = mapped_column(JSON, default=dict)
    operator: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("user.guid", ondelete="SET NULL")
    )
    session_id: Mapped[str | None] = mapped_column(String(80), unique=True)
    due_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        server_default=func.now(), onupdate=func.now()
    )
    approved_at: Mapped[datetime | None]
    version: Mapped[int] = mapped_column(default=1)
    __mapper_args__ = {"version_id_col": version, "eager_defaults": True}


class BuildReceipt(Base):
    """One download event, coalesced with all other requests for the same files."""

    __tablename__ = "game_build_receipt"
    download_guid: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    build: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("game_build.guid", ondelete="CASCADE"), index=True
    )
    requester: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("user.guid", ondelete="SET NULL")
    )
    notified_at: Mapped[datetime | None]


class BuildSeat(Base):
    """The build remains pinned through parking and reconnects, until confirmed shutdown."""

    __tablename__ = "game_build_seat"
    guid: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    build: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("game_build.guid", ondelete="RESTRICT"), index=True
    )
    owner: Mapped[uuid.UUID] = mapped_column(index=True)
    session_id: Mapped[str | None] = mapped_column(String(80), unique=True)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class BuildPlayer(Base):
    """Reset only this user's private changes to this build, not their saves."""

    __tablename__ = "game_build_player"
    build: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("game_build.guid", ondelete="CASCADE"), primary_key=True
    )
    owner: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("user.guid", ondelete="CASCADE"), primary_key=True
    )
    generation: Mapped[uuid.UUID] = mapped_column(default=uuid.uuid4)


class SetupRule(Base):
    """Opt-in unattended processing for one known, reviewed package of one game."""

    __tablename__ = "game_setup_rule"
    guid: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    game_guid: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("media_item.guid", ondelete="CASCADE"), index=True
    )
    release: Mapped[str] = mapped_column(String(160))
    operator: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("user.guid", ondelete="CASCADE")
    )
    policy: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    __table_args__ = (Index("uq_game_setup_rule", "game_guid", "release", unique=True),)
