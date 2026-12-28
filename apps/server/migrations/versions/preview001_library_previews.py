"""Store per-library live preview settings on the existing preview switch."""

import sqlalchemy as sa
from alembic import op

revision = "preview001"
down_revision = "optimize001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "overlay_template",
        sa.Column("preview", sa.JSON(none_as_null=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("overlay_template", "preview")
