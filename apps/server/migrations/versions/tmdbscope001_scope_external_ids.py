"""Scope TMDB numbers to their owner's media type without changing any IDs."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "tmdbscope001"
down_revision = "history001"
branch_labels = None
depends_on = None

_TABLE = "media_external_id"
_KEY = ["provider", "external_id"]
_FK = "media_external_id_media_item_guid_fkey"
_OLD_UNIQUE = "uq_media_external_id_provider_external"
_OLD_INDEX = "ix_media_external_id_provider_external"


def upgrade():
    op.create_unique_constraint(
        "uq_media_item_guid_type", "media_item", ["guid", "media_type"]
    )
    op.add_column(
        _TABLE,
        sa.Column("media_type", postgresql.ENUM(name="mediatype", create_type=False)),
    )
    op.execute(
        """UPDATE media_external_id e SET media_type = m.media_type
           FROM media_item m WHERE m.guid = e.media_item_guid"""
    )
    op.alter_column(_TABLE, "media_type", nullable=False)
    op.create_foreign_key(
        "fk_media_external_id_owner_type",
        _TABLE,
        "media_item",
        ["media_item_guid", "media_type"],
        ["guid", "media_type"],
        ondelete="CASCADE",
        onupdate="CASCADE",
    )
    op.create_unique_constraint(
        "uq_media_external_id_provider_external_type", _TABLE, [*_KEY, "media_type"]
    )
    op.create_index(
        "uq_media_external_id_unscoped",
        _TABLE,
        _KEY,
        unique=True,
        postgresql_where=sa.text("provider <> 'tmdb'"),
    )
    op.drop_constraint(_FK, _TABLE, type_="foreignkey")
    op.drop_index(_OLD_INDEX, table_name=_TABLE)
    op.drop_constraint(_OLD_UNIQUE, _TABLE, type_="unique")


def downgrade():
    # Fail before changing anything if the old key can no longer represent the data.
    # Never choose a winner or delete the other owner's ID.
    op.create_unique_constraint(_OLD_UNIQUE, _TABLE, _KEY)
    op.create_index(_OLD_INDEX, _TABLE, _KEY)
    op.create_foreign_key(
        _FK, _TABLE, "media_item", ["media_item_guid"], ["guid"], ondelete="CASCADE"
    )
    op.drop_index("uq_media_external_id_unscoped", table_name=_TABLE)
    op.drop_constraint(
        "uq_media_external_id_provider_external_type", _TABLE, type_="unique"
    )
    op.drop_constraint("fk_media_external_id_owner_type", _TABLE, type_="foreignkey")
    op.drop_column(_TABLE, "media_type")
    op.drop_constraint("uq_media_item_guid_type", "media_item", type_="unique")
