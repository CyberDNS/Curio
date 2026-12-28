"""Remember whether an article's page was checked for a paywall

Existing articles are marked as not checked yet, so that the next fetch runs
read the pages of the recent ones and set their paywall flag.

Revision ID: a8e3c5f1d7b2
Revises: f7d2b8e4a3c9
Create Date: 2026-12-28 12:00:00.000000

"""

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision = "a8e3c5f1d7b2"
down_revision = "f7d2b8e4a3c9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "articles",
        sa.Column(
            "paywall_checked", sa.Boolean(), nullable=False, server_default=sa.false()
        ),
    )
    op.add_column(
        "articles",
        sa.Column(
            "paywall_check_attempts",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
    )


def downgrade() -> None:
    with op.batch_alter_table("articles") as batch:
        batch.drop_column("paywall_check_attempts")
        batch.drop_column("paywall_checked")
