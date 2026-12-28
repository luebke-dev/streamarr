"""Private store observations and versioned PC game installations."""

import sqlalchemy as sa
from alembic import op

revision = "installs001"
down_revision = "assistant001"
branch_labels = None
depends_on = None


def _account(name):
    return sa.Column(name, sa.Uuid(), sa.ForeignKey("user.guid", ondelete="SET NULL"))


def _timestamp(name):
    return sa.Column(name, sa.DateTime(), server_default=sa.func.now(), nullable=False)


def upgrade():
    op.create_table(
        "store_library",
        sa.Column(
            "owner",
            sa.Uuid(),
            sa.ForeignKey("user.guid", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("store", sa.String(16), primary_key=True),
        sa.Column("binding", sa.Uuid(), nullable=False),
        sa.Column("steam_account", sa.Uuid()),
        sa.Column("sync_id", sa.Uuid(), nullable=False),
        sa.Column("share_with_admin", sa.Boolean(), nullable=False),
        sa.Column("host", sa.String(64), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        _timestamp("requested_at"),
        sa.Column("refreshed_at", sa.DateTime()),
        sa.Column("games", sa.JSON(), nullable=False),
        sa.Column("version", sa.Uuid(), nullable=False),
    )
    op.create_table(
        "game_build",
        sa.Column("guid", sa.Uuid(), primary_key=True),
        sa.Column(
            "game_guid",
            sa.Uuid(),
            sa.ForeignKey("media_item.guid", ondelete="RESTRICT"),
            nullable=False,
            index=True,
        ),
        sa.Column("fingerprint", sa.String(64), nullable=True, unique=True),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column("product", sa.String(128), nullable=False),
        sa.Column("edition", sa.String(100), nullable=False),
        sa.Column("platform", sa.String(20), nullable=False),
        sa.Column("release", sa.String(160), nullable=False),
        sa.Column("components", sa.JSON(), nullable=False),
        sa.Column("host", sa.String(64), nullable=False),
        sa.Column("source_path", sa.Text(), nullable=False),
        sa.Column("source_title", sa.Text(), nullable=False),
        sa.Column("manifest", sa.JSON(), nullable=False),
        sa.Column("attempt", sa.Uuid(), nullable=False, unique=True),
        sa.Column("phase", sa.String(32), nullable=False),
        sa.Column("reason", sa.String(64)),
        sa.Column("plan", sa.JSON(), nullable=False),
        sa.Column("profile", sa.JSON(), nullable=False),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("agent", sa.JSON(), nullable=False),
        _account("operator"),
        sa.Column("session_id", sa.String(80), unique=True),
        sa.Column("due_at", sa.DateTime()),
        _timestamp("created_at"),
        _timestamp("updated_at"),
        sa.Column("approved_at", sa.DateTime()),
        sa.Column("version", sa.Integer(), nullable=False),
    )
    op.create_index("ix_build_store", "game_build", ["source", "product"])
    op.create_index("ix_build_ready", "game_build", ["phase", "due_at"])
    op.create_table(
        "game_build_receipt",
        sa.Column("download_guid", sa.Uuid(), primary_key=True),
        sa.Column(
            "build",
            sa.Uuid(),
            sa.ForeignKey("game_build.guid", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        _account("requester"),
        sa.Column("notified_at", sa.DateTime()),
    )
    op.create_table(
        "game_build_seat",
        sa.Column("guid", sa.Uuid(), primary_key=True),
        sa.Column(
            "build",
            sa.Uuid(),
            sa.ForeignKey("game_build.guid", ondelete="RESTRICT"),
            index=True,
            nullable=False,
        ),
        sa.Column("owner", sa.Uuid(), index=True, nullable=False),
        sa.Column("session_id", sa.String(80), unique=True),
        _timestamp("created_at"),
    )

    op.create_table(
        "game_build_player",
        sa.Column(
            "build",
            sa.Uuid(),
            sa.ForeignKey("game_build.guid", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "owner",
            sa.Uuid(),
            sa.ForeignKey("user.guid", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("generation", sa.Uuid(), nullable=False),
    )
    op.create_table(
        "game_setup_rule",
        sa.Column("guid", sa.Uuid(), primary_key=True),
        sa.Column(
            "game_guid",
            sa.Uuid(),
            sa.ForeignKey("media_item.guid", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("release", sa.String(160), nullable=False),
        sa.Column(
            "operator",
            sa.Uuid(),
            sa.ForeignKey("user.guid", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("policy", sa.JSON(), nullable=False),
        _timestamp("created_at"),
    )
    op.create_index(
        "uq_game_setup_rule", "game_setup_rule", ["game_guid", "release"], unique=True
    )


def downgrade():
    for table in (
        "game_setup_rule",
        "game_build_player",
        "game_build_seat",
        "game_build_receipt",
        "game_build",
        "store_library",
    ):
        op.drop_table(table)
