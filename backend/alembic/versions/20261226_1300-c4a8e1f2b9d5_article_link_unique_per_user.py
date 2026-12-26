"""Make an article's link unique per user instead of per instance

Every user who follows a feed gets their own copy of its articles.

Revision ID: c4a8e1f2b9d5
Revises: b7d2e4a91c03
Create Date: 2026-12-26 13:00:00.000000

"""

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision = "c4a8e1f2b9d5"
down_revision = "b7d2e4a91c03"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_index("ix_articles_link", table_name="articles")
    op.create_index("ix_articles_link", "articles", ["link"], unique=False)
    op.create_unique_constraint(
        "uq_articles_user_link", "articles", ["user_id", "link"]
    )


def downgrade() -> None:
    duplicate = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT link FROM articles GROUP BY link HAVING COUNT(*) > 1 LIMIT 1"
            )
        )
        .first()
    )
    if duplicate is not None:
        raise RuntimeError(
            "Cannot downgrade: several users have an article with the same link, "
            "and the older schema allows each link only once"
        )
    op.drop_constraint("uq_articles_user_link", "articles", type_="unique")
    op.drop_index("ix_articles_link", table_name="articles")
    op.create_index("ix_articles_link", "articles", ["link"], unique=True)
