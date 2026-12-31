"""Remember which feeds were subscribed before a personal address

Revision ID: a4c8e2f6b9d1
Revises: f3b7d1a9c5e2
Create Date: 2026-12-31 10:00:00.000000

"""

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision = "a4c8e2f6b9d1"
down_revision = "f3b7d1a9c5e2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Existing rows are false: such a feed follows its personal address
    op.add_column(
        "feeds",
        sa.Column(
            "subscribed_before_personal",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )


def downgrade() -> None:
    op.drop_column("feeds", "subscribed_before_personal")
