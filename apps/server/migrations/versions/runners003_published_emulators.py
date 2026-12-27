"""Follow the release channel for untouched, seeded standalone emulators only."""

from uuid import NAMESPACE_URL, uuid5

import sqlalchemy as sa
from alembic import op

revision = "runners003"
down_revision = "runners002"
branch_labels = None
depends_on = None


def _change(*, reverse: bool) -> None:
    db = op.get_bind()
    for slug in ("ps5", "switch", "switch2", "xboxone", "xboxseries"):
        repo = "xvalkyrie" if slug in {"xboxone", "xboxseries"} else slug
        old = f"ghcr.io/luebke-dev/streamarr-{slug}:local"
        new = f"ghcr.io/luebke-dev/streamarr-{repo}:dev"
        db.execute(
            sa.text(
                """UPDATE container_profile SET docker_image=:target
                   WHERE guid=:id AND name=:slug AND kind='emulator' AND is_builtin
                   AND runner_guid IS NULL AND launcher IS NULL AND docker_image=:original"""
            ),
            {
                "id": uuid5(NAMESPACE_URL, f"streamarr:runner:{slug}"),
                "slug": slug,
                "original": new if reverse else old,
                "target": old if reverse else new,
            },
        )


def upgrade() -> None:
    _change(reverse=False)


def downgrade() -> None:
    _change(reverse=True)
