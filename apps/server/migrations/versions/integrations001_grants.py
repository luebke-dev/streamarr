"""Revocable user grants for connected apps and scoped personal access tokens."""

import sqlalchemy as sa
from alembic import op

revision = "integrations001"
down_revision = "overlay004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "integration_grant",
        sa.Column("guid", sa.Uuid(), primary_key=True),
        sa.Column(
            "user_guid",
            sa.Uuid(),
            sa.ForeignKey("user.guid", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("client_id", sa.String(256)),
        sa.Column("resource", sa.String(1024), nullable=False),
        sa.Column("scopes", sa.JSON(), nullable=False),
        sa.Column("access_hash", sa.String(64), unique=True, nullable=False),
        sa.Column("refresh_hash", sa.String(64)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_used_at", sa.DateTime(timezone=True)),
        sa.Column("access_expires_at", sa.DateTime(timezone=True)),
        sa.Column("expires_at", sa.DateTime(timezone=True)),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
    )
    op.create_index(
        "ix_integration_grant_user_guid", "integration_grant", ["user_guid"]
    )


def downgrade() -> None:
    op.drop_table("integration_grant")
