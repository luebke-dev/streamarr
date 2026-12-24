"""Keep availability subscriptions in the request inbox."""

import sqlalchemy as sa
from alembic import op

revision = "availability001"
down_revision = "reviews001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute("LOCK TABLE media_watch, media_request IN ACCESS EXCLUSIVE MODE")
    # Earlier ordinary requests created a second watch as a side effect. Do not
    # reinstate cancelled requests or duplicate live ones.
    op.execute("""
        INSERT INTO media_request
            (guid, user_guid, media_item_guid, status, thread, created_at, updated_at)
        SELECT w.guid, w.user_guid, w.media_item_guid, 'watching', '[]',
               COALESCE(w.created_at, CURRENT_TIMESTAMP), COALESCE(w.created_at, CURRENT_TIMESTAMP)
        FROM media_watch w
        WHERE NOT EXISTS (
            SELECT 1 FROM media_request r WHERE r.user_guid=w.user_guid
            AND r.media_item_guid=w.media_item_guid AND (
                r.status IN ('pending','approved','queued','waiting','watching','matched')
                OR r.updated_at >= w.created_at
            )
        )
    """)
    op.drop_table("media_watch")


def downgrade() -> None:
    op.create_table(
        "media_watch",
        sa.Column(
            "guid",
            sa.Uuid(),
            server_default=sa.text("gen_random_uuid()"),
            primary_key=True,
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now()
        ),
        sa.Column(
            "user_guid",
            sa.Uuid(),
            sa.ForeignKey("user.guid", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column(
            "media_item_guid",
            sa.Uuid(),
            sa.ForeignKey("media_item.guid", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.UniqueConstraint(
            "user_guid", "media_item_guid", name="uq_media_watch_user_item"
        ),
    )
    op.execute("""
        INSERT INTO media_watch (guid, created_at, user_guid, media_item_guid)
        SELECT guid, created_at, user_guid, media_item_guid FROM media_request
        WHERE status IN ('watching','matched')
    """)
    op.execute("DELETE FROM media_request WHERE status IN ('watching','matched')")
