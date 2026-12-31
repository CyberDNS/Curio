"""Read articles are seen

An article that was opened was seen too. Articles read before this rule
count as seen from now on; nothing else changes.

Revision ID: a7c3e5f9b1d2
Revises: a4c8e2f6b9d1
Create Date: 2026-12-31 12:00:00.000000

"""

from alembic import op

# revision identifiers, used by Alembic.
revision = "a7c3e5f9b1d2"
down_revision = "a4c8e2f6b9d1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "UPDATE articles SET is_shown = true WHERE is_read = true AND is_shown = false"
    )


def downgrade() -> None:
    # Which of them were seen before cannot be told apart any more
    pass
