"""Add settings table

Revision ID: 7aae23857229
Revises: 8ddc19538838
Create Date: 2026-01-17 22:41:29.960171

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "7aae23857229"
down_revision: str | Sequence[str] | None = "8ddc19538838"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    # Create settings table
    op.create_table(
        "settings",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("key", sa.String(), nullable=False),
        sa.Column("value", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_settings_key"), "settings", ["key"], unique=True)


def downgrade() -> None:
    """Downgrade schema."""
    # Drop settings table
    op.drop_index(op.f("ix_settings_key"), table_name="settings")
    op.drop_table("settings")
