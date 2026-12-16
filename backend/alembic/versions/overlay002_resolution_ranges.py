"""Make the bundled top-right resolution badges mutually exclusive."""

import json

import sqlalchemy as sa

from alembic import op

revision = "overlay002"
down_revision = "acquire002"
branch_labels = None
depends_on = None

_RANGES = (
    ("5a368e50-2857-5e9c-a69c-a1e0fb7089bb", 1080, 2160),
    ("6b5886b0-8f2c-5b1a-bf88-3d963e548001", 720, 1080),
)


def _update(reverse=False):
    for guid, low, high in _RANGES:
        floor = {"field": "resolution.height", "op": "gte", "value": low}
        ceiling = {"field": "resolution.height", "op": "lt", "value": high}
        before = json.dumps({"all": [floor]})
        after = json.dumps({"all": [floor, ceiling]})
        if reverse:
            before, after = after, before
        # The seed migration also uses the current defaults on new installs.
        op.get_bind().execute(
            sa.text(
                """UPDATE overlay_template
                   SET condition = CAST(:after AS jsonb), version = version + 1
                   WHERE guid = CAST(:guid AS uuid) AND is_system
                     AND CAST(condition AS jsonb) = CAST(:before AS jsonb)"""
            ),
            {"guid": guid, "before": before, "after": after},
        )


def upgrade():
    _update()


def downgrade():
    _update(reverse=True)
