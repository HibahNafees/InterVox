"""Premium: the 3-Month Pass gets its own end date, pass_until (T-209)

Additive: one nullable column. Rows that held a pass in plan/premium_until move
it to pass_until, so plan/status/premium_until describe only the subscription.

Revision ID: c3a9d6e1f207
Revises: b8e2f4c71d05
Create Date: 2026-12-14 21:30:00.000000

"""

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = "c3a9d6e1f207"
down_revision = "b8e2f4c71d05"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("billing_accounts", schema=None) as batch_op:
        batch_op.add_column(sa.Column("pass_until", sa.DateTime(), nullable=True))
    op.execute(
        "UPDATE billing_accounts SET pass_until = premium_until, plan = NULL, "
        "status = NULL, premium_until = NULL WHERE plan = 'pass'"
    )


def downgrade():
    # A subscription still running wins; otherwise the pass goes back.
    op.execute(
        "UPDATE billing_accounts SET plan = 'pass', status = 'paid', "
        "premium_until = pass_until WHERE pass_until IS NOT NULL "
        "AND (plan IS NULL OR premium_until IS NULL OR premium_until < pass_until)"
    )
    with op.batch_alter_table("billing_accounts", schema=None) as batch_op:
        batch_op.drop_column("pass_until")
