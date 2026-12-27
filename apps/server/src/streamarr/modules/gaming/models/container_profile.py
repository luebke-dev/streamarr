import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey, Index, func, text, types
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from streamarr.core.database import Base


class ContainerProfile(Base):
    """Either a runner image or a store binding to exactly one runner.

    Games reference either by UUID/name. The binding owns its persistent home
    and arguments. Only the runner provides the image and runtime.
    """

    __tablename__ = "container_profile"
    __table_args__ = (
        Index("uq_profile_launcher", "launcher", unique=True),
        CheckConstraint(
            "(runner_guid IS NULL AND docker_image IS NOT NULL) OR "
            "(runner_guid IS NOT NULL AND runner_guid <> guid AND launcher IS NOT NULL "
            "AND docker_image IS NULL AND kind = 'launcher')",
            name="profile_runner_source",
        ),
    )
    guid: Mapped[uuid.UUID] = mapped_column(
        types.Uuid,
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    created_at: Mapped[datetime | None] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime | None] = mapped_column(
        server_default=func.now(), onupdate=func.now()
    )

    name: Mapped[str] = mapped_column(unique=True, index=True)
    # Opt-in only. A shared image can power many games and just one launcher.
    launcher: Mapped[str | None] = mapped_column(types.String(32))
    kind: Mapped[str] = mapped_column(index=True)
    docker_image: Mapped[str | None] = mapped_column()
    launcher_enabled: Mapped[bool] = mapped_column(default=True, server_default=text("true"))
    runner_guid: Mapped[uuid.UUID | None] = mapped_column(
        types.Uuid, ForeignKey("container_profile.guid", ondelete="RESTRICT"), index=True
    )
    runner: Mapped["ContainerProfile | None"] = relationship(
        remote_side=[guid], lazy="joined", join_depth=1
    )
    runtime_profile: Mapped[str] = mapped_column(
        default="gow-app", server_default="gow-app"
    )

    # Persistent-state scope for the launch's ``/home/retro`` mount:
    # ``"game"`` gives each game its own state (default, legacy behaviour);
    # ``"user"`` shares ONE state per user across all games on this profile
    # (e.g. a single Steam login + one shared library for all Steam games).
    state_scope: Mapped[str] = mapped_column(
        default="game", server_default="game"
    )

    # Shared, admin-controlled container env (string→string). Merged with the
    # per-game env at launch time; JSONB on PostgreSQL, JSON on SQLite (tests).
    env: Mapped[dict] = mapped_column(
        types.JSON().with_variant(JSONB, "postgresql"),
        nullable=False,
        default=dict,
        server_default=text("'{}'"),
    )

    is_builtin: Mapped[bool] = mapped_column(
        default=False, server_default=text("false"), index=True
    )
