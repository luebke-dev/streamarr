"""Review a single stream separately from acquisition requests."""

import sqlalchemy as sa
from alembic import op

revision = "streamgrant001"
down_revision = "libraryaccess001"
branch_labels = None
depends_on = None

NAME = "stream_access_request"


def upgrade() -> None:
    op.create_table(
        NAME,
        sa.Column("guid", sa.Uuid(), primary_key=True),
        sa.Column(
            "user_guid",
            sa.Uuid(),
            sa.ForeignKey("user.guid", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "media_item_guid",
            sa.Uuid(),
            sa.ForeignKey("media_item.guid", ondelete="CASCADE"),
        ),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("library", sa.String()),
        sa.Column("initial_seconds", sa.Integer()),
        sa.Column(
            "created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("reason", sa.String(), nullable=False),
        sa.Column(
            "decided_by", sa.Uuid(), sa.ForeignKey("user.guid", ondelete="SET NULL")
        ),
        sa.Column("minutes", sa.Integer()),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("stream_ref", sa.String(), unique=True),
        sa.Column("session_id", sa.String()),
        sa.Column("device_guid", sa.Uuid()),
    )
    for name in ("user_guid", "media_item_guid", "status", "expires_at", "session_id"):
        op.create_index(f"ix_{NAME}_{name}", NAME, [name])


def downgrade() -> None:
    op.drop_table(NAME)
