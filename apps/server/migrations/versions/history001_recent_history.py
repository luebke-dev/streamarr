"""Support per-user history and session lists in timestamp order."""

from alembic import op

revision = "history001"
down_revision = "device003"
branch_labels = None
depends_on = None

_INDEXES = {
    "ix_viewing_history_user_watched": "last_watched_at",
    "ix_viewing_history_user_updated": "updated_at",
}


def upgrade():
    for name, timestamp in _INDEXES.items():
        op.create_index(
            name, "viewing_history", ["user_guid", timestamp], if_not_exists=True
        )


def downgrade():
    for name in _INDEXES:
        op.drop_index(name, table_name="viewing_history", if_exists=True)
