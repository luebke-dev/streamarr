"""Move game launch metadata and host settings to the Coordinator namespace."""

import sqlalchemy as sa
from alembic import op

revision = "coordinator001"
down_revision = "launchers001"
branch_labels = None
depends_on = None


def _rename(old: str, new: str) -> None:
    db = op.get_bind()
    keys = {"old": old, "new": new}
    # The migration runs with the application stopped. Abort the transaction if
    # either field has already been populated with different launch settings.
    games = """media_type = 'GAMES' AND jsonb_typeof(extra_data) = 'object'
               AND extra_data ? CAST(:old AS text)"""
    conflict = db.scalar(
        sa.text(
            f"""SELECT EXISTS(
                SELECT 1 FROM media_item WHERE {games}
                  AND extra_data ? CAST(:new AS text)
                  AND (extra_data -> CAST(:old AS text))
                      IS DISTINCT FROM (extra_data -> CAST(:new AS text))
            )"""
        ),
        keys,
    )
    if conflict:
        raise RuntimeError("Resolve conflicting game launch metadata before upgrading")
    db.execute(
        sa.text(
            f"""UPDATE media_item SET extra_data =
                (extra_data - CAST(:old AS text)) ||
                jsonb_build_object(CAST(:new AS text), extra_data -> CAST(:old AS text))
                WHERE {games}"""
        ),
        keys,
    )
    # Only change the registry key. Sealed credentials remain bound to the
    # original host ID and URL. The unique constraint prevents overwriting
    # any settings in the target namespace.
    db.execute(
        sa.text(
            """UPDATE settings SET key = CASE
                WHEN key = :registry THEN :target
                ELSE :prefix || substr(key, length(:source) + 1)
               END
               WHERE key = :registry OR starts_with(key, :source)"""
        ),
        {
            "registry": f"computing.{old}_hosts",
            "target": f"computing.{new}_hosts",
            "source": old + ".",
            "prefix": new + ".",
        },
    )


def upgrade() -> None:
    _rename("lightrays", "coordinator")


def downgrade() -> None:
    _rename("coordinator", "lightrays")
