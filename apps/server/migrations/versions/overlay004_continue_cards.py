"""Give Continue cards independent per-library switches in the overlay editor."""

import uuid

import sqlalchemy as sa
from alembic import op

revision = "overlay004"
down_revision = "mcpaccess001"
branch_labels = None
depends_on = None

_INDEX = "uq_overlay_template_badge"
_PREVIEWS = {"MOVIE", "SHOW", "GAME"}


def _continue_badges(originals):
    fields = {}
    for scope, badge, enabled in originals:
        fields.setdefault(scope, {})[badge] = enabled
    for scope, switches in fields.items():
        # Copy the library's choices once. Subsequent edits are independent.
        switches["year"] = True
        if scope in _PREVIEWS:
            switches["live_preview"] = True
        for order, (badge, enabled) in enumerate(switches.items()):
            yield {
                "guid": uuid.uuid5(
                    uuid.NAMESPACE_URL, f"streamarr:continue:{scope}:{badge}"
                ),
                "media_scope": scope,
                "badge": badge,
                "enabled": enabled,
                "name": f"{scope.title()} · Continue · {badge.title()}",
                "z_order": order,
                "continue_card": True,
            }


def upgrade() -> None:
    op.add_column(
        "overlay_template",
        sa.Column(
            "continue_card", sa.Boolean(), nullable=False, server_default=sa.false()
        ),
    )
    op.drop_index(_INDEX, table_name="overlay_template")
    op.create_index(
        _INDEX,
        "overlay_template",
        ["media_scope", "badge", "continue_card"],
        unique=True,
    )
    bind = op.get_bind()
    originals = bind.execute(
        sa.text("""
            SELECT media_scope, badge, enabled FROM overlay_template
            WHERE badge IS NOT NULL AND is_system AND NOT continue_card
            ORDER BY media_scope, z_order
        """)
    )
    rows = list(_continue_badges(originals))
    if rows:
        bind.execute(
            sa.text("""
                INSERT INTO overlay_template
                    (guid, name, media_scope, target, elements, badge, z_order, enabled,
                     is_system, continue_card, version, created_at, updated_at)
                VALUES (:guid, :name, :media_scope, 'POSTER', '[]', :badge, :z_order, :enabled,
                        true, :continue_card, 1, now(), now())
            """),
            rows,
        )


def downgrade() -> None:
    op.execute(
        "DELETE FROM overlay_template WHERE continue_card AND is_system AND badge IS NOT NULL"
    )
    op.drop_index(_INDEX, table_name="overlay_template")
    op.create_index(_INDEX, "overlay_template", ["media_scope", "badge"], unique=True)
    op.drop_column("overlay_template", "continue_card")
