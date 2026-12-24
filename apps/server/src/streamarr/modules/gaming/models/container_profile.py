import uuid
from datetime import datetime

from sqlalchemy import Index, func, text, types
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from streamarr.core.database import Base


class ContainerProfile(Base):
    """Global (not per-user) container profile for Coordinator game launches.

    Describes how a "game" (a generic container) is launched: which Docker
    image, which server-side ``runtime_profile`` Coordinator resolves, and a
    shared, admin-controlled container environment (``env``). Individual games
    reference a profile by name/guid via ``extra_data.coordinator.profile`` and
    may override the image or extend the env per-game.
    """

    __tablename__ = "container_profile"
    __table_args__ = (Index("uq_profile_launcher", "launcher", unique=True),)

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
    docker_image: Mapped[str] = mapped_column()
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
