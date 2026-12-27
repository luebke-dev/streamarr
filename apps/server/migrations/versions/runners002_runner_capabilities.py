"""Enable individual runners and keep custom storage declarations on the runner."""

from uuid import NAMESPACE_URL, uuid5

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "runners002"
down_revision = "runners001"
branch_labels = None
depends_on = None

_TABLE = "container_profile"
_STANDALONE = ("ps5", "switch", "switch2", "xboxone", "xboxseries")
_BINDING = (
    "(runner_guid IS NOT NULL AND runner_guid <> guid AND launcher IS NOT NULL "
    "AND docker_image IS NULL AND kind = 'launcher')"
)


def upgrade() -> None:
    op.alter_column(_TABLE, "launcher_enabled", new_column_name="enabled")
    for field in ("platforms", "save_folders"):
        op.add_column(
            _TABLE,
            sa.Column(field, postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'")),
        )
    db = op.get_bind()
    # Preserve the image, credentials and persistent home of an administrator's
    # directly configured game. A store binding must always point to a runner.
    db.execute(sa.text("""
        UPDATE container_profile SET launcher=NULL, is_builtin=false,
            kind=CASE WHEN kind='launcher' THEN 'custom' ELSE kind END
        WHERE runner_guid IS NULL AND (launcher IS NOT NULL OR kind='launcher')
    """))
    db.execute(sa.text("""
        UPDATE container_profile SET runtime_profile='gow-app'
        WHERE runtime_profile='gow-steam'
    """))
    op.drop_constraint("profile_runner_source", _TABLE, type_="check")
    op.create_check_constraint(
        "profile_runner_source", _TABLE,
        "(runner_guid IS NULL AND launcher IS NULL AND docker_image IS NOT NULL "
        "AND kind <> 'launcher') OR " + _BINDING,
    )
    for slug in _STANDALONE:
        row = db.execute(sa.text("""
            SELECT guid, kind, launcher FROM container_profile WHERE name=:slug
        """), {"slug": slug}).first()
        if row:
            if row.kind != "emulator" or row.launcher:
                raise RuntimeError(f"Runner name conflict for {slug}. Rename the existing profile first.")
            # A local emulator with the reserved name was already in use.
            db.execute(sa.text("UPDATE container_profile SET is_builtin=true WHERE guid=:id"), {"id": row.guid})
            continue
        db.execute(sa.text("""
            INSERT INTO container_profile
                (guid, name, kind, docker_image, runtime_profile, env, state_scope,
                 is_builtin, enabled, created_at, updated_at)
            VALUES (:id, :slug, 'emulator', :image, 'gow-app', '{}', 'game',
                    true, false, now(), now())
        """), {
            "id": uuid5(NAMESPACE_URL, f"streamarr:runner:{slug}"),
            "slug": slug,
            "image": f"ghcr.io/luebke-dev/streamarr-{slug}:local",
        })


def downgrade() -> None:
    # Preserve every existing game reference, including customized emulator pins.
    op.drop_constraint("profile_runner_source", _TABLE, type_="check")
    op.create_check_constraint(
        "profile_runner_source", _TABLE,
        "(runner_guid IS NULL AND docker_image IS NOT NULL) OR " + _BINDING,
    )
    for field in ("platforms", "save_folders"):
        op.drop_column(_TABLE, field)
    op.alter_column(_TABLE, "enabled", new_column_name="launcher_enabled")
