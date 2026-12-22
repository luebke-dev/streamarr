"""Bind provider customers to users and track verified event delivery."""

import sqlalchemy as sa
from alembic import op

revision = "billinglink001"
down_revision = "handoff001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "billing_customer",
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("user.guid", ondelete="CASCADE"), primary_key=True),
        sa.Column("provider", sa.String(48), primary_key=True),
        sa.Column("live", sa.Boolean(), primary_key=True),
        sa.Column("customer_id", sa.String(255), nullable=False),
        sa.UniqueConstraint("provider", "live", "customer_id", name="uq_billing_customer_external"),
    )
    op.create_table(
        "billing_receipt",
        sa.Column("event_id", sa.String(255), primary_key=True),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.add_column("user_subscription", sa.Column("checkout", sa.JSON()))
    op.add_column("user_subscription", sa.Column("last_provider_change", sa.BigInteger()))


def downgrade() -> None:
    op.drop_column("user_subscription", "last_provider_change")
    op.drop_column("user_subscription", "checkout")
    op.drop_table("billing_receipt")
    op.drop_table("billing_customer")
