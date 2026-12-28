"""The main text of short articles' pages, and a switch per source

Articles get a column for the main text of their page, read when the feed sent
only a teaser; existing articles have none. Every source gets the switch, on.

Revision ID: c1e7a9b3d5f2
Revises: b9d4f6a2e3c7
Create Date: 2026-12-28 15:00:00.000000

"""

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision = "c1e7a9b3d5f2"
down_revision = "b9d4f6a2e3c7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("articles", sa.Column("full_text", sa.Text(), nullable=True))
    op.add_column(
        "feeds",
        sa.Column(
            "load_full_text",
            sa.Boolean(),
            nullable=False,
            server_default=sa.true(),
        ),
    )


def downgrade() -> None:
    op.drop_column("feeds", "load_full_text")
    op.drop_column("articles", "full_text")
