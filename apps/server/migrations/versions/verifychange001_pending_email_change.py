"""Allow a single outstanding email change per account."""

import sqlalchemy as sa
from alembic import op

revision = "verifychange001"
down_revision = "mcpgrants001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("user", sa.Column("pending_email_change_id", sa.Uuid(), nullable=True))


def downgrade() -> None:
    op.drop_column("user", "pending_email_change_id")
