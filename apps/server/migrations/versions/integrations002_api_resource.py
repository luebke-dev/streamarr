"""Use the main API audience for existing personal grants, preserving revocations."""

import sqlalchemy as sa
from alembic import op

revision = "integrations002"
down_revision = "integrations001"
branch_labels = None
depends_on = None


def _audience(source: str, dest: str) -> None:
    grants = sa.table("integration_grant", sa.column("resource", sa.String()))
    resource = grants.c.resource
    op.execute(
        grants.update()
        .where(resource.endswith(source))
        .values(
            resource=sa.func.substr(resource, 1, sa.func.length(resource) - len(source))
            + sa.literal(dest)
        )
    )


def upgrade() -> None:
    _audience("/api/integrations", "/api")


def downgrade() -> None:
    _audience("/api", "/api/integrations")
