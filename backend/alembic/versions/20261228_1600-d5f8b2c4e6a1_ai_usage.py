"""AI usage per user and day, and a per-user daily limit

Every user gets one row per day with the articles the AI rated and the tokens
the provider reported. A user's own daily limit starts empty: the instance's
default applies, and without one there is no limit.

Revision ID: d5f8b2c4e6a1
Revises: c4e7a9b1d3f5
Create Date: 2026-12-28 16:00:00.000000

"""

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision = "d5f8b2c4e6a1"
down_revision = "c4e7a9b1d3f5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ai_usage",
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("articles", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("tokens", sa.BigInteger(), nullable=False, server_default="0"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("user_id", "day"),
    )
    op.add_column("users", sa.Column("ai_daily_limit", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("users", "ai_daily_limit")
    op.drop_table("ai_usage")
