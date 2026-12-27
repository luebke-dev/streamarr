"""Allow groups and accounts to restrict the server-wide MCP permission."""

import sqlalchemy as sa
from alembic import op

revision = "mcpaccess001"
down_revision = "usage001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "group",
        sa.Column(
            "mcp_enabled", sa.Boolean(), nullable=False, server_default=sa.true()
        ),
    )
    op.add_column("user", sa.Column("mcp_enabled", sa.Boolean(), nullable=True))


def downgrade() -> None:
    op.drop_column("user", "mcp_enabled")
    op.drop_column("group", "mcp_enabled")
