"""Remember the chosen controller layout and the actual game owner."""

import sqlalchemy as sa
from alembic import op

revision = "partyplay002"
down_revision = "partyplay001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "watch_party",
        sa.Column("game_mode", sa.String(8), nullable=False, server_default="single"),
    )
    op.add_column("watch_party", sa.Column("game_host_id", sa.Uuid()))
    # Previously all running shared games had four pads and were run by the creator.
    op.execute(
        "UPDATE watch_party SET game_mode = 'multi', game_host_id = owner_id "
        "WHERE game_session_id IS NOT NULL"
    )


def downgrade() -> None:
    op.drop_column("watch_party", "game_host_id")
    op.drop_column("watch_party", "game_mode")
