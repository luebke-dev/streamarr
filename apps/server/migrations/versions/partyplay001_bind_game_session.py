"""Bind a shared game to one Watch Party. Controller seats live with the game."""

import sqlalchemy as sa
from alembic import op

revision = "partyplay001"
down_revision = "console001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("watch_party", sa.Column("game_session_id", sa.String(16)))
    op.create_index(
        "ix_watch_party_game_session_id",
        "watch_party",
        ["game_session_id"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("ix_watch_party_game_session_id", table_name="watch_party")
    op.drop_column("watch_party", "game_session_id")
