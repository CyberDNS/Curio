"""When a reader opened an article

Curio learns which sources a reader prefers from the articles they open.
Existing articles have no open recorded, so every reader starts without one.

Revision ID: a8e3c5d7f1b2
Revises: a8c3e5f1d2b6
Create Date: 2026-12-28 12:00:00.000000

"""

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision = "a8e3c5d7f1b2"
down_revision = "a8c3e5f1d2b6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("articles", sa.Column("opened_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("articles") as batch:
        batch.drop_column("opened_at")
