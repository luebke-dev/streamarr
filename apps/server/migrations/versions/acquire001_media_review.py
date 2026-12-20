"""Media requests, problem reports and reversible upgrades."""

from alembic import op
import sqlalchemy as sa

revision = "acquire001"
down_revision = "twitch001"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "media_item",
        sa.Column("deferred_until", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_media_item_deferred_until", "media_item", ["deferred_until"])
    op.create_table(
        "media_case",
        sa.Column("guid", sa.Uuid(), primary_key=True),
        sa.Column(
            "user_guid",
            sa.Uuid(),
            sa.ForeignKey("user.guid", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column(
            "media_item_guid",
            sa.Uuid(),
            sa.ForeignKey("media_item.guid", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("status", sa.String(), nullable=False, index=True),
        sa.Column("quality", sa.String(), nullable=False),
        sa.Column("thread", sa.JSON(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    op.create_table(
        "archived_file",
        sa.Column("guid", sa.Uuid(), primary_key=True),
        sa.Column(
            "media_item_guid",
            sa.Uuid(),
            sa.ForeignKey("media_item.guid", ondelete="RESTRICT"),
            nullable=False,
            index=True,
        ),
        sa.Column("original", sa.String(), nullable=False),
        sa.Column("stored", sa.String(), nullable=False, unique=True),
        sa.Column("metadata_snapshot", sa.JSON(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )


def downgrade():
    if op.get_bind().execute(sa.text("SELECT count(*) FROM archived_file")).scalar():
        raise RuntimeError("Restore archived files before downgrading")
    op.drop_index("ix_media_item_deferred_until", table_name="media_item")
    op.drop_column("media_item", "deferred_until")
    op.drop_table("archived_file")
    op.drop_table("media_case")
