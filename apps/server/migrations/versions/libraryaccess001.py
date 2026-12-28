"""Group and account library permissions and history-independent time budgets."""

import sqlalchemy as sa
from alembic import op

revision = "libraryaccess001"
down_revision = "preview001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for name in ("user", "group"):
        op.add_column(name, sa.Column("library_rules", sa.JSON(none_as_null=True)))
        op.add_column(name, sa.Column("request_access", sa.Boolean()))
        op.add_column(name, sa.Column("request_time", sa.Boolean()))
        op.add_column(name, sa.Column("request_outside_hours", sa.Boolean()))
        for right in ("party_join", "party_create", "party_control"):
            op.add_column(name, sa.Column(right, sa.Boolean()))
    op.add_column("group", sa.Column("parental_max_age", sa.Integer()))
    op.create_table(
        "library_usage",
        sa.Column(
            "user_id",
            sa.Uuid(),
            sa.ForeignKey("user.guid", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("library", sa.String(16), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("user_id", "library", "started_at"),
        sa.CheckConstraint("ended_at >= started_at", name="usage_interval_order"),
    )
    op.create_index("ix_library_usage_ended_at", "library_usage", ["ended_at"])


def downgrade() -> None:
    op.drop_table("library_usage")
    op.drop_column("group", "parental_max_age")
    for name in ("group", "user"):
        for right in ("party_join", "party_create", "party_control"):
            op.drop_column(name, right)
        op.drop_column(name, "request_outside_hours")
        op.drop_column(name, "request_time")
        op.drop_column(name, "request_access")
        op.drop_column(name, "library_rules")
