"""Publish a game profile as a launcher without adding titles to the catalog."""

import sqlalchemy as sa
from alembic import op

revision = "launchers001"
down_revision = "billinglink001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "user",
        sa.Column(
            "game_launchers_enabled",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )
    op.add_column("container_profile", sa.Column("launcher", sa.String(32)))
    op.create_index(
        "uq_profile_launcher", "container_profile", ["launcher"], unique=True
    )
    # Keep custom images, launch commands, private homes and direct starts untouched.
    op.execute(
        "UPDATE container_profile SET launcher='steam' "
        "WHERE is_builtin AND name='steam' AND kind='steam' "
        "AND state_scope='user' AND runtime_profile IN ('gow-steam', 'gow-app') "
        "AND docker_image='ghcr.io/games-on-whales/steam:edge' "
        "AND (env::jsonb = '{}'::jsonb OR env::jsonb = "
        """'{"STEAM_STARTUP_FLAGS":"-bigpicture steam://rungameid/{app_ref}"}'::jsonb)"""
    )
    # Keep the existing hero, active sessions and direct starts first. Give
    # administrators a normal, movable section in their own games layout.
    op.execute(
        """
        WITH placement AS (
            SELECT l.guid,
                COALESCE(min(s.order_index) FILTER (WHERE s.section_type = 'platforms'),
                         max(s.order_index) + 1, 0) AS position
            FROM page_layout l
            JOIN libraries b ON l.library_guid = b.guid AND b.type='GAMES'
            LEFT JOIN page_section s ON s.layout_guid=l.guid
            GROUP BY l.guid
            HAVING count(*) FILTER (WHERE s.section_type='game_launchers') = 0
        ), shifted AS (
            UPDATE page_section s SET order_index=s.order_index+1 FROM placement p
            WHERE s.layout_guid=p.guid AND s.order_index>=p.position
        )
        INSERT INTO page_section (guid, created_at, updated_at, layout_guid, section_type, order_index)
        SELECT gen_random_uuid(), now(), now(), guid, 'game_launchers', position FROM placement
        """
    )


def downgrade() -> None:
    op.execute(
        """
        WITH removed AS (
            DELETE FROM page_section WHERE section_type='game_launchers'
            RETURNING layout_guid, order_index
        )
        UPDATE page_section s SET order_index=s.order_index-1 FROM removed r
        WHERE s.layout_guid=r.layout_guid AND s.order_index>r.order_index
        """
    )
    op.drop_index("uq_profile_launcher", table_name="container_profile")
    op.drop_column("container_profile", "launcher")
    op.drop_column("user", "game_launchers_enabled")
