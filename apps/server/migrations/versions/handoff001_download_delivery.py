"""Keep a durable submission and import receipt for each download."""

import sqlalchemy as sa
from alembic import op

revision = "handoff001"
down_revision = "scanclaims001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("download", sa.Column("dispatch_started_at", sa.DateTime()))
    op.add_column("download", sa.Column("import_receipt", sa.JSON()))
    op.add_column("download", sa.Column("import_due_at", sa.DateTime()))
    op.create_index("ix_download_import_due_at", "download", ["import_due_at"])


def downgrade() -> None:
    op.drop_index("ix_download_import_due_at", table_name="download")
    op.drop_column("download", "import_due_at")
    op.drop_column("download", "import_receipt")
    op.drop_column("download", "dispatch_started_at")
