"""Move per-viewer poster fields under per-library overlay templates."""

import json
import uuid

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "overlay003"
down_revision = "retention001"
branch_labels = None
depends_on = None

_ORIGINAL = ("MOVIE", "SHOW", "BOTH")
_FIELDS = {
    "MOVIE": ("availability", "resolution", "hdr", "age", "progress"),
    "SHOW": ("availability", "resolution", "hdr", "age", "progress"),
    "MUSIC": ("availability", "format", "age", "progress"),
    "GAME": ("availability", "age"),
    "BOOK": ("availability", "format", "age", "progress"),
    "AUDIOBOOK": ("availability", "format", "age", "progress"),
}
_FIXED = {
    "overlay-4k",
    "overlay-1080p",
    "overlay-720p",
    "overlay-downloadable",
    "overlay-pg",
    "overlay-hevc",
}


def _scope_enum(*values):
    # Replacing the type allows the new values to be used in the same transaction.
    op.execute("ALTER TYPE overlaymediascope RENAME TO previous_overlaymediascope")
    postgresql.ENUM(*values, name="overlaymediascope").create(op.get_bind())
    op.execute(
        "ALTER TABLE overlay_template ALTER COLUMN media_scope TYPE overlaymediascope "
        "USING media_scope::text::overlaymediascope"
    )
    op.execute("DROP TYPE previous_overlaymediascope")


def _fixed_templates():
    from streamarr.modules.collections.smart.defaults import OVERLAY_DEFAULTS

    return [entry for entry in OVERLAY_DEFAULTS if entry["slug"] in _FIXED]


def _badges():
    for scope, fields in _FIELDS.items():
        for order, field in enumerate(fields):
            yield {
                "guid": uuid.uuid5(
                    uuid.NAMESPACE_URL, f"streamarr:poster:{scope}:{field}"
                ),
                "name": f"{scope.title()} · {field.title()}",
                "media_scope": scope,
                "badge": field,
                "z_order": order,
                "enabled": True,
            }


def upgrade() -> None:
    bind = op.get_bind()
    _scope_enum(*_FIELDS, "BOTH")
    op.add_column("overlay_template", sa.Column("badge", sa.String(24)))
    op.create_index(
        "uq_overlay_template_badge",
        "overlay_template",
        ["media_scope", "badge"],
        unique=True,
    )
    # Only replace the immutable factory templates. Keep custom compositions,
    # even those using the exact same names. Discard stale mixed render indexes.
    for entry in _fixed_templates():
        params = {"guid": uuid.UUID(entry["guid"])}
        bind.execute(
            sa.text("""
            DELETE FROM overlay_application a USING overlay_application b, overlay_template t
            WHERE t.guid = :guid AND t.is_system AND b.template_guid = t.guid
              AND a.media_item_guid = b.media_item_guid AND a.target = b.target
        """),
            params,
        )
        bind.execute(
            sa.text("DELETE FROM overlay_template WHERE guid = :guid AND is_system"),
            params,
        )
    bind.execute(
        sa.text("""
        INSERT INTO overlay_template
            (guid, name, media_scope, target, elements, badge, z_order, enabled, is_system, version, created_at, updated_at)
        VALUES (:guid, :name, :media_scope, 'POSTER', '[]', :badge, :z_order, :enabled, true, 1, now(), now())
    """),
        list(_badges()),
    )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.scalar(
        sa.text("""
        SELECT EXISTS(SELECT 1 FROM overlay_template
            WHERE badge IS NULL AND media_scope NOT IN ('MOVIE', 'SHOW', 'BOTH'))
    """)
    ):
        raise RuntimeError(
            "Export new library templates before downgrading the overlay schema."
        )
    op.execute("DELETE FROM overlay_template WHERE badge IS NOT NULL AND is_system")
    op.drop_index("uq_overlay_template_badge", table_name="overlay_template")
    op.drop_column("overlay_template", "badge")
    _scope_enum(*_ORIGINAL)
    for entry in _fixed_templates():
        bind.execute(
            sa.text("""
            INSERT INTO overlay_template
                (guid, name, description, media_scope, target, condition, elements, z_order, enabled, is_system, version, created_at, updated_at)
            VALUES (:guid, :name, :description, 'BOTH', 'POSTER', CAST(:condition AS jsonb),
                CAST(:elements AS jsonb), :z_order, false, true, 1, now(), now())
            ON CONFLICT (guid) DO NOTHING
        """),
            {
                **entry,
                "guid": uuid.UUID(entry["guid"]),
                "condition": json.dumps(entry["condition"]),
                "elements": json.dumps(entry["elements"]),
            },
        )
