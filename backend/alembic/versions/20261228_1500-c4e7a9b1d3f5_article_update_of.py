"""A story that develops comes back as an update

An article that brings its story back as an update points to the article the
reader had seen. Existing stories have no updates, so the column starts empty.

Revision ID: c4e7a9b1d3f5
Revises: b9d4f6a2e3c7
Create Date: 2026-12-28 15:00:00.000000

"""

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision = "c4e7a9b1d3f5"
down_revision = "b9d4f6a2e3c7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("articles", sa.Column("update_of_id", sa.Integer(), nullable=True))
    op.create_foreign_key(
        "fk_articles_update_of_id",
        "articles",
        "articles",
        ["update_of_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint("fk_articles_update_of_id", "articles", type_="foreignkey")
    op.drop_column("articles", "update_of_id")
