"""Separate acquisition requests from playback issues without losing threads."""

import sqlalchemy as sa
from alembic import op

revision = "reviews001"
down_revision = "coordinator001"
branch_labels = None
depends_on = None

COMMON = "guid, user_guid, media_item_guid, status, thread, created_at, updated_at"


def _table(name, *specific):
    op.create_table(
        name,
        sa.Column("guid", sa.Uuid(), primary_key=True),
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
        sa.Column("status", sa.String(), nullable=False, index=True),
        sa.Column("thread", sa.JSON(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        *specific,
    )


def _lock(names):
    if op.get_bind().dialect.name == "postgresql":
        op.execute(f"LOCK TABLE {names} IN ACCESS EXCLUSIVE MODE")


def _verify_counts():
    if op.get_bind().scalar(
        sa.text("""
        SELECT (SELECT count(*) FROM media_case) !=
               (SELECT count(*) FROM media_request) + (SELECT count(*) FROM media_issue)
    """)
    ):
        raise RuntimeError("Review totals do not match, refusing to replace the tables")


def upgrade():
    _lock("media_case")
    if op.get_bind().scalar(
        sa.text("""
        SELECT EXISTS (
            SELECT 1 FROM media_case WHERE kind <> 'request'
              AND (quality <> 'auto' OR dispatch_id IS NOT NULL)
        )
    """)
    ):
        raise RuntimeError(
            "Resolve request-only fields on playback issues before upgrading"
        )
    # All requests now follow live library rules, also after a downgrade.
    _table(
        "media_request",
        sa.Column("dispatch_id", sa.Uuid()),
    )
    _table(
        "media_issue",
        sa.Column("reason", sa.String(), nullable=False),
        sa.Column("automation_action", sa.String()),
        sa.Column("automation_state", sa.String(), index=True),
        sa.Column(
            "candidate_guid",
            sa.Uuid(),
            sa.ForeignKey("media_release.guid", ondelete="SET NULL"),
        ),
        sa.Column(
            "download_guid",
            sa.Uuid(),
            sa.ForeignKey("download.guid", ondelete="SET NULL"),
        ),
    )
    op.execute(f"""
        INSERT INTO media_request ({COMMON}, dispatch_id)
        SELECT {COMMON}, dispatch_id FROM media_case WHERE kind = 'request'
    """)
    op.execute(f"""
        INSERT INTO media_issue ({COMMON}, reason)
        SELECT {COMMON}, kind FROM media_case WHERE kind <> 'request'
    """)
    _verify_counts()
    op.drop_table("media_case")


def downgrade():
    _lock("media_request, media_issue")
    _table(
        "media_case",
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("quality", sa.String(), nullable=False),
        sa.Column("dispatch_id", sa.Uuid()),
    )
    op.execute(f"""
        INSERT INTO media_case ({COMMON}, kind, quality, dispatch_id)
        SELECT {COMMON}, 'request', 'auto', dispatch_id FROM media_request
    """)
    op.execute(f"""
        INSERT INTO media_case ({COMMON}, kind, quality)
        SELECT {COMMON}, reason, 'auto' FROM media_issue
    """)
    _verify_counts()
    op.drop_table("media_issue")
    op.drop_table("media_request")
