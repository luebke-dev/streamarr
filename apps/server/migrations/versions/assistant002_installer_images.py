"""Use a single switch for the installation assistant and installer frames."""

import sqlalchemy as sa
from alembic import op

revision = "assistant002"
down_revision = "ytasset001"
branch_labels = None
depends_on = None

_settings = sa.table(
    "assistant_settings",
    sa.column("id", sa.Integer),
    sa.column("config", sa.JSON),
    sa.column("version", sa.Integer),
)


def _convert(*, downgrade: bool) -> None:
    db = op.get_bind()
    config = db.scalar(
        sa.select(_settings.c.config).where(_settings.c.id == 1).with_for_update()
    )
    if not config or "installation" not in config:
        return
    installation = dict(config["installation"])
    enabled = installation.get("enabled") is True
    if downgrade:
        installation["share_screenshots"] = enabled
    else:
        # A previous opt-in to text suggestions does not authorize frames.
        shared = installation.pop("share_screenshots", False)
        installation["enabled"] = enabled and shared is True
        if not installation["enabled"]:
            installation["automatic"] = False
    db.execute(
        _settings.update()
        .where(_settings.c.id == 1)
        .values(
            config={**config, "installation": installation},
            version=_settings.c.version + 1,
        )
    )


def upgrade() -> None:
    _convert(downgrade=False)


def downgrade() -> None:
    _convert(downgrade=True)
