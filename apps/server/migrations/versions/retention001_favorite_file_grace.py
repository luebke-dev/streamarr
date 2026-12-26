"""Track only files present when the last favorite is removed."""

import sqlalchemy as sa
from alembic import op

revision = "retention001"
down_revision = "dispatch002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "file_retention",
        sa.Column("file_guid", sa.Uuid(), primary_key=True),
        sa.Column(
            "media_item_guid",
            sa.Uuid(),
            sa.ForeignKey("media_item.guid", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "library_guid",
            sa.Uuid(),
            sa.ForeignKey("libraries.guid", ondelete="SET NULL"),
        ),
        sa.Column("file_path", sa.String(), nullable=False),
        sa.Column("marked_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("checked_at", sa.DateTime(timezone=True)),
        sa.Column("removed_at", sa.DateTime(timezone=True)),
        sa.Column("identity", sa.JSON(), nullable=False),
        sa.Column("trickplay_key", sa.String()),
        sa.Column("metadata_snapshot", sa.JSON(), nullable=False),
    )
    op.create_index(
        "ix_file_retention_media_item_guid", "file_retention", ["media_item_guid"]
    )
    op.create_index("ix_file_retention_file_path", "file_retention", ["file_path"])
    op.create_index(
        "ix_file_retention_due",
        "file_retention",
        ["library_guid", "removed_at", "marked_at"],
    )


def downgrade() -> None:
    op.drop_table("file_retention")
