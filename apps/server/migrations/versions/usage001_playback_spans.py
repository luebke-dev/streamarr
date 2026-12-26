"""Measure active playback intervals from now on, without backfilling positions."""

import sqlalchemy as sa
from alembic import op

revision = "usage001"
down_revision = "overlay003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "playback_spans",
        sa.Column("guid", sa.Uuid(), primary_key=True),
        sa.Column(
            "history_guid",
            sa.Uuid(),
            sa.ForeignKey("viewing_history.guid", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_position", sa.Integer()),
        sa.Column("client", sa.String(16)),
        sa.Column("display_resolution", sa.String(16)),
        sa.Column("stream_resolution", sa.String(16)),
        sa.Column("video_codec", sa.String(16)),
        sa.Column("audio_codec", sa.String(16)),
        sa.Column("method", sa.String(16)),
        sa.Column("connection", sa.String(16)),
        sa.Column("network", sa.String(16)),
    )
    op.create_index(
        "ix_playback_spans_history_end", "playback_spans", ["history_guid", "ended_at"]
    )
    op.create_index("ix_playback_spans_end", "playback_spans", ["ended_at"])


def downgrade() -> None:
    op.drop_table("playback_spans")
