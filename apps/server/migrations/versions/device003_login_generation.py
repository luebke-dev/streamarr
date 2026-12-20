"""Track revocation independently for each signed-in device."""

import sqlalchemy as sa

from alembic import op

revision = "device003"
down_revision = "overlay002"
branch_labels = None
depends_on = None


def upgrade():
    if "session_id" not in {c["name"] for c in sa.inspect(op.get_bind()).get_columns("device")}:
        op.add_column("device", sa.Column("session_id", sa.Uuid(), nullable=True))


def downgrade():
    op.drop_column("device", "session_id")
