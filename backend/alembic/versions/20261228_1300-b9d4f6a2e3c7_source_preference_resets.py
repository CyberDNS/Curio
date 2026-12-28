"""When a reader reset a learned source preference

A reader can reset what Curio learned about a source; from then on only newer
opens and down-votes count for it. No reader has reset anything yet.

Revision ID: b9d4f6a2e3c7
Revises: a8e3c5d7f1b2
Create Date: 2026-12-28 13:00:00.000000

"""

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision = "b9d4f6a2e3c7"
down_revision = "a8e3c5d7f1b2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "source_preference_resets",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("feed_id", sa.Integer(), nullable=False),
        sa.Column("reset_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["feed_id"], ["feeds.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "feed_id", name="uq_source_preference_reset"),
    )
    op.create_index(
        "ix_source_preference_resets_user_id",
        "source_preference_resets",
        ["user_id"],
    )
    op.create_index(
        "ix_source_preference_resets_feed_id",
        "source_preference_resets",
        ["feed_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_source_preference_resets_feed_id", table_name="source_preference_resets"
    )
    op.drop_index(
        "ix_source_preference_resets_user_id", table_name="source_preference_resets"
    )
    op.drop_table("source_preference_resets")
