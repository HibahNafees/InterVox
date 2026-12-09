"""Premium billing: billing_accounts, free_uses, stripe_events, exempt spend (T-204)

Additive only: three new tables and one new column with a default.

Revision ID: b8e2f4c71d05
Revises: 57a06fd91019
Create Date: 2026-12-09 21:00:00.000000

"""

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = "b8e2f4c71d05"
down_revision = "57a06fd91019"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "billing_accounts",
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("stripe_customer_id", sa.String(length=64), nullable=True),
        sa.Column("plan", sa.String(length=16), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=True),
        sa.Column("stripe_subscription_id", sa.String(length=64), nullable=True),
        sa.Column("premium_until", sa.DateTime(), nullable=True),
        sa.Column(
            "cancel_at_period_end", sa.Boolean(), server_default="0", nullable=False
        ),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("user_id"),
        sa.UniqueConstraint("stripe_customer_id"),
        sa.UniqueConstraint("stripe_subscription_id"),
    )
    op.create_table(
        "free_uses",
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("feature", sa.String(length=32), nullable=False),
        sa.Column("used", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("user_id", "feature"),
    )
    op.create_table(
        "stripe_events",
        sa.Column("id", sa.String(length=255), nullable=False),
        sa.Column("type", sa.String(length=64), nullable=False),
        sa.Column("received_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("usage_limits", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column(
                "exempt_spend_usd",
                sa.Numeric(precision=10, scale=6, asdecimal=False),
                server_default="0",
                nullable=False,
            )
        )


def downgrade():
    with op.batch_alter_table("usage_limits", schema=None) as batch_op:
        batch_op.drop_column("exempt_spend_usd")
    op.drop_table("stripe_events")
    op.drop_table("free_uses")
    op.drop_table("billing_accounts")
