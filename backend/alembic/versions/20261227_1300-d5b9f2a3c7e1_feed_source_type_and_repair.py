"""Add a feed's source type (feed or news sitemap) and the repair suggestion

Revision ID: d5b9f2a3c7e1
Revises: d5b9e3a7c1f4
Create Date: 2026-12-27 13:00:00.000000

"""

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision = "d5b9f2a3c7e1"
down_revision = "d5b9e3a7c1f4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "feeds",
        sa.Column("source_type", sa.String(), nullable=False, server_default="rss"),
    )
    op.add_column("feeds", sa.Column("suggested_url", sa.String(), nullable=True))
    op.add_column(
        "feeds", sa.Column("suggested_source_type", sa.String(), nullable=True)
    )
    op.add_column("feeds", sa.Column("rediscovered_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    sitemap = (
        op.get_bind()
        .execute(sa.text("SELECT id FROM feeds WHERE source_type != 'rss' LIMIT 1"))
        .first()
    )
    if sitemap is not None:
        raise RuntimeError(
            "Cannot downgrade: some feeds are news sitemaps, which the older "
            "schema cannot tell from RSS feeds. Delete them first."
        )
    op.drop_column("feeds", "rediscovered_at")
    op.drop_column("feeds", "suggested_source_type")
    op.drop_column("feeds", "suggested_url")
    op.drop_column("feeds", "source_type")
