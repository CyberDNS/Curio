"""Indexes for the rows that point at an article

Deleting an article makes SQLite look for the rows that point at it: the
other articles of its story, the articles that came as its update, and the
reader's opens. Without these indexes each look read a whole table, so the
clean-up of many old articles held the write lock for minutes.

Revision ID: 9d2f6b8e4a17
Revises: 7c4e2a9f1b63
Create Date: 2027-01-04 00:00:00

"""

from alembic import op


# revision identifiers, used by Alembic.
revision = "9d2f6b8e4a17"
down_revision = "7c4e2a9f1b63"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index("ix_articles_duplicate_of", "articles", ["duplicate_of_id"])
    op.create_index("ix_articles_update_of", "articles", ["update_of_id"])
    op.create_index("ix_article_opens_article", "article_opens", ["article_id"])


def downgrade() -> None:
    op.drop_index("ix_article_opens_article", table_name="article_opens")
    op.drop_index("ix_articles_update_of", table_name="articles")
    op.drop_index("ix_articles_duplicate_of", table_name="articles")
