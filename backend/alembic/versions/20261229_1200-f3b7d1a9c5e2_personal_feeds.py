"""Personal feed addresses of a reader's paid sources

A feed can be marked as the reader's personal address for a source they pay
for. Existing feeds stay ordinary.

Revision ID: f3b7d1a9c5e2
Revises: e6a9c3d5f7b2
Create Date: 2026-12-29 12:00:00.000000

"""

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision = "f3b7d1a9c5e2"
down_revision = "e6a9c3d5f7b2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "feeds",
        sa.Column(
            "is_personal", sa.Boolean(), nullable=False, server_default=sa.false()
        ),
    )


def downgrade() -> None:
    # Without the mark a personal address would be shown and shared like any
    # other: remove those feeds; their articles stay with their reader
    personal = "SELECT id FROM feeds WHERE is_personal"
    op.execute(f"UPDATE articles SET feed_id = NULL WHERE feed_id IN ({personal})")
    op.execute(f"DELETE FROM source_preference_resets WHERE feed_id IN ({personal})")
    op.execute("DELETE FROM feeds WHERE is_personal")
    op.drop_column("feeds", "is_personal")
