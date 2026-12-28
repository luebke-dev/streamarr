"""Store the assistant credentials separately and schedule localized descriptions."""

import sqlalchemy as sa
from alembic import op

revision = "assistant001"
down_revision = "permissioncaps001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "assistant_settings",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column("config", sa.JSON(), nullable=False),
        sa.Column("credential", sa.Text()),
        sa.Column("version", sa.Integer(), nullable=False),
    )
    op.create_table(
        "description_job",
        sa.Column("guid", sa.Uuid(), primary_key=True),
        sa.Column(
            "item_guid",
            sa.Uuid(),
            sa.ForeignKey("media_item.guid", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("language", sa.String(3), nullable=False),
        sa.Column("source_revision", sa.String(64), nullable=False),
        sa.Column("model", sa.String(200), nullable=False),
        sa.Column("prompt_revision", sa.String(64), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("error", sa.String(48)),
        sa.Column("due_at", sa.DateTime(), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("lease", sa.Uuid()),
        sa.Column("description", sa.Text()),
        sa.UniqueConstraint("item_guid", "language", name="uq_description_target"),
    )
    op.create_index("ix_description_due", "description_job", ["state", "due_at"])


def downgrade() -> None:
    op.drop_table("description_job")
    op.drop_table("assistant_settings")
