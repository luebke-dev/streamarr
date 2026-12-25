"""Retain separate plays while keeping exactly one resume slot per user and item."""

import sqlalchemy as sa
from alembic import op

revision = "plays001"
down_revision = "partyplay002"
branch_labels = None
depends_on = None

_TABLE = "viewing_history"
_OWNER = ["user_guid", "media_item_guid"]


def upgrade() -> None:
    op.add_column(
        _TABLE,
        sa.Column("is_current", sa.Boolean(), nullable=False, server_default=sa.true()),
    )
    op.add_column(_TABLE, sa.Column("playback_id", sa.Uuid(), nullable=True))
    op.create_index(
        "uq_viewing_history_current",
        _TABLE,
        _OWNER,
        unique=True,
        postgresql_where=sa.text("is_current"),
        sqlite_where=sa.text("is_current"),
    )
    op.create_index(
        "uq_viewing_history_play",
        _TABLE,
        [*_OWNER, "playback_id"],
        unique=True,
    )
    op.drop_constraint("uq_viewing_history_user_item", _TABLE, type_="unique")


def downgrade() -> None:
    # Restore the old uniqueness rule *before* removing any columns. PostgreSQL
    # rejects the downgrade if it would require discarding existing plays.
    op.create_unique_constraint("uq_viewing_history_user_item", _TABLE, _OWNER)
    op.drop_index("uq_viewing_history_play", table_name=_TABLE)
    op.drop_index("uq_viewing_history_current", table_name=_TABLE)
    op.drop_column(_TABLE, "playback_id")
    op.drop_column(_TABLE, "is_current")
