"""Track the active job generation of approved requests."""

from alembic import op
import sqlalchemy as sa

revision = "acquire002"
down_revision = "acquire001"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("media_case", sa.Column("dispatch_id", sa.Uuid(), nullable=True))


def downgrade():
    op.drop_column("media_case", "dispatch_id")
