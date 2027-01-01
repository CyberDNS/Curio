"""Articles: large texts last, and indexes for putting the newspaper together

A row held its large texts (embedding, content, page text) before the columns
the newspaper reads, so reading any of those read the texts too, and a build
read every kept article in full. The table is copied once with the large
texts at the end of each row (the data stays as it is), and indexes answer
the newspaper's filters without reading the rows.

Revision ID: 7c4e2a9f1b63
Revises: 5e7a9c1b3d20
Create Date: 2027-01-03 00:00:00

"""

from alembic import op


# revision identifiers, used by Alembic.
revision = "7c4e2a9f1b63"
down_revision = "5e7a9c1b3d20"
branch_labels = None
depends_on = None


# The columns in their new order: the large texts last, the embedding at the end
COLUMNS = (
    "id",
    "user_id",
    "feed_id",
    "category_id",
    "title",
    "link",
    "description",
    "author",
    "published_date",
    "publisher",
    "llm_title",
    "llm_subtitle",
    "llm_summary",
    "llm_category_suggestion",
    "image_urls",
    "language",
    "subject_en",
    "summary",
    "relevance_score",
    "user_vote",
    "vote_updated_at",
    "adjusted_relevance_score",
    "score_adjustment_reason",
    "is_duplicate",
    "duplicate_of_id",
    "update_of_id",
    "paywalled",
    "paywall_checked",
    "paywall_check_attempts",
    "newspaper_appearances",
    "is_read",
    "opened_at",
    "is_dismissed",
    "is_shown",
    "seen_at",
    "created_at",
    "updated_at",
    "newsletter_html",
    "content",
    "full_text",
    "title_embedding",
)


def upgrade() -> None:
    with op.batch_alter_table(
        "articles", recreate="always", partial_reordering=[COLUMNS]
    ):
        pass
    op.create_index(
        "ix_articles_user_created",
        "articles",
        [
            "user_id",
            "created_at",
            "feed_id",
            "opened_at",
            "user_vote",
            "vote_updated_at",
        ],
    )
    op.create_index(
        "ix_articles_user_updated",
        "articles",
        ["user_id", "updated_at", "newspaper_appearances"],
    )
    op.create_index(
        "ix_articles_user_duplicate_of",
        "articles",
        ["user_id", "duplicate_of_id", "created_at"],
    )
    op.create_index(
        "ix_articles_user_vote", "articles", ["user_id", "user_vote", "updated_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_articles_user_vote", table_name="articles")
    op.drop_index("ix_articles_user_duplicate_of", table_name="articles")
    op.drop_index("ix_articles_user_updated", table_name="articles")
    op.drop_index("ix_articles_user_created", table_name="articles")
