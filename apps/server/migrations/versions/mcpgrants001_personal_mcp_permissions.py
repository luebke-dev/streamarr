"""Keep existing MCP credentials restricted to the catalog."""

import sqlalchemy as sa
from alembic import op

revision = "mcpgrants001"
down_revision = "tmdbscope001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "api_key",
        sa.Column("mcp_permissions", sa.JSON(), nullable=False, server_default="[]"),
    )


def downgrade() -> None:
    op.drop_column("api_key", "mcp_permissions")
