"""Add dismissed and shown to articles

Opened (is_read), dismissed and shown are three separate facts. Until now an
article counted as read as soon as its card was on screen, so for recent
articles the read flag mostly means "shown": those become shown and unread,
or the front page would lose them. Older articles keep their read flag.

Revision ID: d5b9e3a7c1f4
Revises: c3a8f1d5e2b7
Create Date: 2026-12-27 12:00:00.000000

"""

from datetime import timedelta

import sqlalchemy as sa

from alembic import op
from app.core.clock import utcnow

# revision identifiers, used by Alembic.
revision = "d5b9e3a7c1f4"
down_revision = "c3a8f1d5e2b7"
branch_labels = None
depends_on = None

# Articles of the front page come from this window
RECENT = timedelta(hours=24)


def upgrade() -> None:
    op.add_column(
        "articles",
        sa.Column(
            "is_dismissed",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )
    op.add_column(
        "articles",
        sa.Column(
            "is_shown",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )
    # created_at is stored as UTC without a timezone
    op.get_bind().execute(
        sa.text(
            "UPDATE articles SET is_shown = true, is_read = false "
            "WHERE is_read = true AND created_at >= :since"
        ),
        {"since": utcnow() - RECENT},
    )


def downgrade() -> None:
    # Shown articles counted as read before
    op.execute("UPDATE articles SET is_read = true WHERE is_shown = true")
    op.drop_column("articles", "is_shown")
    op.drop_column("articles", "is_dismissed")
