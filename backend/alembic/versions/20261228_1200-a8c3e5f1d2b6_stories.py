"""Stories: language, English subject line, flat groups

An article remembers its language and one neutral English line about its
subject, so articles in different languages can join the same story.

Articles about the same subject become one flat group per reader: every
member points straight at the root of its story. Until now a new best article
re-pointed only the old original, which left chains; those are followed to
their root. Links that point at nothing or at the article itself are dropped.

Revision ID: a8c3e5f1d2b6
Revises: a8e3c5f1d7b2
Create Date: 2026-12-28 12:00:00.000000

"""

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision = "a8c3e5f1d2b6"
down_revision = "a8e3c5f1d7b2"
branch_labels = None
depends_on = None

# A chain is never this long; the limit only guards against a loop
MAX_CHAIN = 50


def flatten_stories(conn) -> None:
    """Point every member of a story straight at the story's root."""
    # A link to itself, or a duplicate whose root is gone, is no story
    conn.execute(
        sa.text("UPDATE articles SET duplicate_of_id = NULL WHERE duplicate_of_id = id")
    )
    for _ in range(MAX_CHAIN):
        moved = conn.execute(
            sa.text(
                "UPDATE articles SET duplicate_of_id = ("
                " SELECT parent.duplicate_of_id FROM articles AS parent"
                " WHERE parent.id = articles.duplicate_of_id)"
                " WHERE duplicate_of_id IN ("
                " SELECT parent.id FROM articles AS parent"
                " WHERE parent.duplicate_of_id IS NOT NULL"
                " AND parent.duplicate_of_id <> articles.id)"
            )
        ).rowcount
        if not moved:
            break
    # Whatever is still part of a loop becomes its own story
    conn.execute(
        sa.text(
            "UPDATE articles SET duplicate_of_id = NULL WHERE duplicate_of_id IN ("
            " SELECT parent.id FROM articles AS parent"
            " WHERE parent.duplicate_of_id IS NOT NULL)"
        )
    )
    conn.execute(
        sa.text("UPDATE articles SET duplicate_of_id = NULL WHERE duplicate_of_id = id")
    )
    # Roots are not duplicates, members are
    conn.execute(
        sa.text(
            "UPDATE articles SET is_duplicate = false "
            "WHERE duplicate_of_id IS NULL AND is_duplicate = true"
        )
    )
    conn.execute(
        sa.text(
            "UPDATE articles SET is_duplicate = true "
            "WHERE duplicate_of_id IS NOT NULL AND is_duplicate = false"
        )
    )


def upgrade() -> None:
    op.add_column("articles", sa.Column("language", sa.String(), nullable=True))
    op.add_column("articles", sa.Column("subject_en", sa.Text(), nullable=True))
    flatten_stories(op.get_bind())


def downgrade() -> None:
    # The flat groups are valid "duplicate of" links, so they stay
    op.drop_column("articles", "subject_en")
    op.drop_column("articles", "language")
