"""Allow independent controls for game clocks and parking on both card layouts."""

import uuid

import sqlalchemy as sa
from alembic import op

revision = "overlay005"
down_revision = "runners003"
branch_labels = None
depends_on = None


def _clocks():
    for continuing in (True, False):
        group = "continue" if continuing else "poster"
        for order, field in enumerate(("play_time", "parking"), start=10):
            yield {
                "guid": uuid.uuid5(
                    uuid.NAMESPACE_URL, f"streamarr:{group}:GAME:{field}"
                ),
                "name": f"Game · {group.title()} · {field.replace('_', ' ').title()}",
                "badge": field,
                "enabled": continuing,
                "z_order": order,
                "continue_card": continuing,
            }


def upgrade() -> None:
    # Continue originally inherited every poster switch. A manual edit
    # updates updated_at, including when a user explicitly turns it back on.
    op.execute(
        "UPDATE overlay_template SET enabled = false "
        "WHERE is_system AND continue_card AND badge = 'availability' "
        "AND enabled AND created_at = updated_at"
    )
    op.get_bind().execute(
        sa.text("""
            INSERT INTO overlay_template
                (guid, name, media_scope, target, elements, badge, z_order, enabled,
                 is_system, continue_card, version, created_at, updated_at)
            VALUES (:guid, :name, 'GAME', 'POSTER', '[]', :badge, :z_order, :enabled,
                    true, :continue_card, 1, now(), now())
        """),
        list(_clocks()),
    )


def downgrade() -> None:
    op.get_bind().execute(
        sa.text("DELETE FROM overlay_template WHERE guid = :guid AND is_system"),
        [{"guid": row["guid"]} for row in _clocks()],
    )
