"""Persist the requested scheduling priority on the existing download."""

import sqlalchemy as sa
from alembic import op

revision = "dispatch002"
down_revision = "plays001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "download",
        sa.Column(
            "priority", sa.SmallInteger(), nullable=False, server_default=sa.text("5")
        ),
    )


def downgrade() -> None:
    op.drop_column("download", "priority")
