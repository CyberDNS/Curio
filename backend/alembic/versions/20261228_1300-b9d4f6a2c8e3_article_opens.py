"""Articles a reader opened, as signals for their subjects

Each open keeps the article's embedding, title and source, so it outlives the
article. Nothing is filled in: being marked read never meant being opened, so
every reader starts without opens.

Revision ID: b9d4f6a2c8e3
Revises: a8e3c5d7f1b2
Create Date: 2026-12-28 13:00:00.000000

"""

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision = "b9d4f6a2c8e3"
down_revision = "a8e3c5d7f1b2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "article_opens",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "article_id",
            sa.Integer(),
            sa.ForeignKey("articles.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("story_id", sa.Integer(), nullable=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("source_name", sa.Text(), nullable=True),
        sa.Column("embedding", sa.Text(), nullable=True),
        sa.Column("opened_at", sa.DateTime(), nullable=False),
    )
    op.create_index(
        "ix_article_opens_user_opened", "article_opens", ["user_id", "opened_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_article_opens_user_opened", table_name="article_opens")
    op.drop_table("article_opens")
