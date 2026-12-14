"""Private, encrypted Twitch broadcast credentials per account."""

import sqlalchemy as sa

from alembic import op

revision = "twitch001"
down_revision = "mediatype001"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "twitch_credential",
        sa.Column(
            "user_id",
            sa.Uuid(),
            sa.ForeignKey("user.guid", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("sealed", sa.LargeBinary(), nullable=False),
    )


def downgrade():
    op.drop_table("twitch_credential")
