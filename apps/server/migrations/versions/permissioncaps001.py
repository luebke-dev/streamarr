"""Add group access controls and allow a deliberate reset to inherited launchers."""

import sqlalchemy as sa
from alembic import op

revision = "permissioncaps001"
down_revision = "streamgrant001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("watch_party", sa.Column("game_platform", sa.String(32)))
    op.add_column("group", sa.Column("game_launchers_enabled", sa.Boolean()))
    op.add_column("group", sa.Column("remote_access_enabled", sa.Boolean()))
    op.add_column("group", sa.Column("access_schedules", sa.JSON(none_as_null=True)))
    # Keep every current grant and denial. Null is reserved for inheritance.
    op.alter_column(
        "user",
        "game_launchers_enabled",
        existing_type=sa.Boolean(),
        nullable=True,
        server_default=None,
    )


def downgrade() -> None:
    op.drop_column("watch_party", "game_platform")
    op.execute(
        'UPDATE "user" SET game_launchers_enabled = FALSE WHERE game_launchers_enabled IS NULL'
    )
    op.alter_column(
        "user",
        "game_launchers_enabled",
        existing_type=sa.Boolean(),
        nullable=False,
        server_default=sa.false(),
    )
    for name in ("access_schedules", "remote_access_enabled", "game_launchers_enabled"):
        op.drop_column("group", name)
