"""Separate store bindings from runner images. Persistent home keys never change."""

from uuid import NAMESPACE_URL, uuid5

import sqlalchemy as sa
from alembic import op

revision = "runners001"
down_revision = "integrations002"
branch_labels = None
depends_on = None

_STORES = {
    "steam": "linux",
    "heroic": "linux",
    "prismlauncher": "linux",
    "itchio": "linux",
    "battlenet": "wine",
    "ea-app": "wine",
    "ubisoft-connect": "wine",
    "rockstar-games-launcher": "wine",
    "epic-games-store": "wine",
    "gog-galaxy": "wine",
}


def _guid(kind):
    return uuid5(NAMESPACE_URL, f"streamarr:runner:{kind}")


def upgrade() -> None:
    op.add_column(
        "container_profile",
        sa.Column("launcher_enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
    )
    op.add_column("container_profile", sa.Column("runner_guid", sa.Uuid()))
    op.create_index("ix_container_profile_runner_guid", "container_profile", ["runner_guid"])
    op.create_foreign_key(
        "fk_profile_runner", "container_profile", "container_profile",
        ["runner_guid"], ["guid"], ondelete="RESTRICT",
    )
    op.alter_column("container_profile", "docker_image", nullable=True)
    op.create_check_constraint(
        "profile_runner_source", "container_profile",
        "(runner_guid IS NULL AND docker_image IS NOT NULL) OR "
        "(runner_guid IS NOT NULL AND runner_guid <> guid AND launcher IS NOT NULL "
        "AND docker_image IS NULL AND kind = 'launcher')",
    )
    db = op.get_bind()
    names = set(db.scalars(sa.text("SELECT name FROM container_profile")))
    for kind in ("linux", "wine"):
        # A previous downgrade keeps the seeded images for any games using
        # them. Reuse those rows and keep administrator image pins intact.
        existing = db.execute(sa.text("""
            SELECT kind, is_builtin, launcher FROM container_profile WHERE guid=:id
        """), {"id": _guid(kind)}).first()
        if existing:
            if existing.kind != kind or not existing.is_builtin or existing.launcher:
                raise RuntimeError(f"Runner id conflict for {kind}")
            continue
        name = kind
        while name in names:
            name = f"runner-{name}"
        db.execute(sa.text("""
            INSERT INTO container_profile
                (guid, name, kind, docker_image, runtime_profile, env, state_scope,
                 is_builtin, created_at, updated_at)
            VALUES (:guid, :name, :kind, :image, 'gow-app', '{}', 'game', true, now(), now())
        """), {"guid": _guid(kind), "name": name, "kind": kind,
             "image": f"ghcr.io/luebke-dev/streamarr-runner-{kind}:dev"})
    # Recognise only the project's old defaults. Never silently change which
    # image runs a custom command, or migrate a custom host to another home.
    rows = db.execute(sa.text("""
        SELECT guid, launcher, docker_image, state_scope
        FROM container_profile WHERE launcher IS NOT NULL
    """)).mappings().all()
    for row in rows:
        key = row["launcher"]
        if key not in _STORES:
            db.execute(sa.text(
                "UPDATE container_profile SET launcher=NULL WHERE guid=:id"
            ), {"id": row["guid"]})
            continue
        old_runner = {"steam": "steam", "heroic": "heroic-games-launcher",
                      "prismlauncher": "prismlauncher"}.get(key, "lutris")
        if row["state_scope"] != "user" or row["docker_image"] not in {
            f"ghcr.io/luebke-dev/streamarr-runner-{_STORES[key]}:dev",
            f"ghcr.io/luebke-dev/streamarr-launcher-{key}:v1",
            f"ghcr.io/luebke-dev/streamarr-game-{old_runner}:v1",
            f"ghcr.io/games-on-whales/{old_runner}:edge",
        }:
            continue
        db.execute(sa.text("""
            UPDATE container_profile SET kind='launcher', runner_guid=:runner,
                docker_image=NULL, runtime_profile='gow-app',
                env=env::jsonb - 'LUTRIS_ARGS' - 'WOLF_LUTRIS_GAMEPAD_UI_ENABLE'
                    - 'WOLF_LUTRIS_SKIP_CREATE_DIRS'
            WHERE guid=:id
        """), {"runner": _guid(_STORES[key]), "id": row["guid"]})


def downgrade() -> None:
    # Preserve new binding names, UUIDs, user data and deployment-specific images.
    op.drop_constraint("profile_runner_source", "container_profile", type_="check")
    op.execute("""
        UPDATE container_profile b SET docker_image=r.docker_image,
            kind=r.kind, launcher=CASE WHEN b.launcher_enabled THEN b.launcher ELSE NULL END
        FROM container_profile r WHERE r.guid=b.runner_guid
    """)
    op.alter_column("container_profile", "docker_image", nullable=False)
    op.drop_constraint("fk_profile_runner", "container_profile", type_="foreignkey")
    op.drop_index("ix_container_profile_runner_guid", table_name="container_profile")
    op.drop_column("container_profile", "runner_guid")
    op.drop_column("container_profile", "launcher_enabled")
