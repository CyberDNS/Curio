"""Paywalled articles and the sources a reader subscribes to

An article remembers whether its source puts it behind a paywall. A feed
remembers whether its reader pays for the source. Existing rows are free and
not subscribed.

Revision ID: f7d2b8e4a3c9
Revises: e6c1a9d4b2f8
Create Date: 2026-12-27 15:00:00.000000

"""

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision = "f7d2b8e4a3c9"
down_revision = "e6c1a9d4b2f8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "feeds",
        sa.Column(
            "is_subscribed", sa.Boolean(), nullable=False, server_default=sa.false()
        ),
    )
    op.add_column(
        "articles",
        sa.Column("paywalled", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    with op.batch_alter_table("articles") as batch:
        batch.drop_column("paywalled")
    with op.batch_alter_table("feeds") as batch:
        batch.drop_column("is_subscribed")
