"""Articles: when they were first seen, opened or dismissed

A story the reader dealt with on an earlier day than an edition's stays out of
it. Articles already seen, opened or dismissed get the latest time stored for
them (their last change, else when they were opened or came in): on the day
of the update they count as dealt with that day, so what the reader saw that
day keeps its place until the day is over.

Revision ID: 5e7a9c1b3d20
Revises: 0a1b2c3d4e5f
Create Date: 2027-01-02 00:00:00

"""

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "5e7a9c1b3d20"
down_revision = "0a1b2c3d4e5f"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("articles", sa.Column("seen_at", sa.DateTime(), nullable=True))
    op.execute(
        "UPDATE articles SET seen_at = COALESCE(updated_at, opened_at, created_at) "
        "WHERE is_shown = 1 OR is_read = 1 OR is_dismissed = 1"
    )


def downgrade() -> None:
    with op.batch_alter_table("articles") as batch:
        batch.drop_column("seen_at")
