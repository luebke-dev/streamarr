"""Enforce one managed file per library, media item and path."""

from alembic import op

revision = "scanclaims001"
down_revision = "verifychange001"
branch_labels = None
depends_on = None

_NAME = "uq_media_file_library_item_path"


def upgrade() -> None:
    # Multi-episode files are shared. Do not merge independent rows or
    # claim legacy files with NULL library_guid in a schema migration.
    op.create_index(
        _NAME,
        "media_file",
        ["library_guid", "media_item_guid", "file_path"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index(_NAME, table_name="media_file")
