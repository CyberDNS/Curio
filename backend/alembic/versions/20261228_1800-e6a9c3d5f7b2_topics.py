"""Topics as sources, and the publisher of an article a topic found

A topic is a feed row of the source type "topic" that keeps its search words,
language, region and site. Its articles come from many sites and keep the
publisher's name. Existing feeds and articles get empty values.

Revision ID: e6a9c3d5f7b2
Revises: e2a6c8d4f1b3
Create Date: 2026-12-28 18:00:00.000000

"""

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision = "e6a9c3d5f7b2"
down_revision = "e2a6c8d4f1b3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("feeds", sa.Column("topic_words", sa.String(), nullable=True))
    op.add_column("feeds", sa.Column("topic_language", sa.String(), nullable=True))
    op.add_column("feeds", sa.Column("topic_region", sa.String(), nullable=True))
    op.add_column("feeds", sa.Column("topic_site", sa.String(), nullable=True))
    op.add_column("articles", sa.Column("publisher", sa.String(), nullable=True))


def downgrade() -> None:
    # Topics cannot be fetched without their fields; their articles stay,
    # like those of a deleted feed
    topics = "SELECT id FROM feeds WHERE source_type = 'topic'"
    op.execute(f"UPDATE articles SET feed_id = NULL WHERE feed_id IN ({topics})")
    op.execute("DELETE FROM feeds WHERE source_type = 'topic'")
    op.drop_column("articles", "publisher")
    op.drop_column("feeds", "topic_site")
    op.drop_column("feeds", "topic_region")
    op.drop_column("feeds", "topic_language")
    op.drop_column("feeds", "topic_words")
