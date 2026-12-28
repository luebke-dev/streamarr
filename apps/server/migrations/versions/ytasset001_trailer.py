"""Separate verified trailer files from the main movie or series."""

import sqlalchemy as sa
from alembic import op

revision = "ytasset001"
down_revision = "installs001"
branch_labels = None
depends_on = None


def upgrade():
    op.create_index(
        "uq_downloader_ytdlp",
        "downloader",
        ["type"],
        unique=True,
        postgresql_where=sa.text("type = 'ytdlp_downloader'"),
        sqlite_where=sa.text("type = 'ytdlp_downloader'"),
    )
    op.create_table(
        "trailer_asset",
        sa.Column("guid", sa.Uuid(), primary_key=True),
        sa.Column(
            "item_guid",
            sa.Uuid(),
            sa.ForeignKey("media_item.guid", ondelete="CASCADE"),
            index=True,
            nullable=False,
        ),
        sa.Column(
            "created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("imported_at", sa.DateTime()),
        sa.Column("source_id", sa.String(), nullable=False),
        sa.Column("inspection", sa.JSON(), nullable=False),
        sa.Column("variant", sa.JSON(), nullable=False),
        sa.Column("slot", sa.String(), unique=True),
    )


def downgrade():
    op.drop_table("trailer_asset")
    op.drop_index("uq_downloader_ytdlp", "downloader")
