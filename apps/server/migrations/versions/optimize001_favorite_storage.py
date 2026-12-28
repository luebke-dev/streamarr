"""Opt-in favorite storage jobs and reversible replacements."""

import sqlalchemy as sa
from alembic import op

revision = "optimize001"
down_revision = "overlay005"
branch_labels = None
depends_on = None

_DATES = (("media_file", "optimization_due_at"), ("archived_file", "restore_until"))


def upgrade() -> None:
    for table, date in _DATES:
        op.add_column(
            table, sa.Column("optimization", sa.JSON(none_as_null=True), nullable=True)
        )
        op.add_column(table, sa.Column(date, sa.DateTime(timezone=True), nullable=True))
        op.create_index(f"ix_{table}_{date}", table, [date])


def downgrade() -> None:
    for table, date in _DATES:
        op.drop_index(f"ix_{table}_{date}", table_name=table)
        op.drop_column(table, date)
        op.drop_column(table, "optimization")
