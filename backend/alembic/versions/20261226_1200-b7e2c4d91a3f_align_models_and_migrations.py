"""align_models_and_migrations

Brings every 1.9 database to the schema the migrations describe. A database the
migrations built already has all of this, so for it the upgrade changes nothing.
A database whose tables the app created on startup (and that was then stamped at
the 1.9 revision) lacks the indexes, unique constraints, server defaults and NOT NULL
columns that only the migrations created; this adds them without touching rows.

Revision ID: b7e2c4d91a3f
Revises: f6744f212bbe
Create Date: 2026-12-26 12:00:00.000000

"""

import logging

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision = "b7e2c4d91a3f"
down_revision = "f6744f212bbe"
branch_labels = None
depends_on = None

logger = logging.getLogger("alembic.runtime.migration")

# (table, column, type, server default): NOT NULL with a default in the migrations
NOT_NULL_COLUMNS = [
    ("categories", "is_deleted", sa.Boolean(), "false"),
    ("articles", "is_duplicate", sa.Boolean(), "false"),
    ("articles", "user_vote", sa.Integer(), "0"),
]

# (name, table, columns)
INDEXES = [
    ("ix_articles_published_date", "articles", ["published_date"]),
    ("ix_articles_category_id", "articles", ["category_id"]),
    ("ix_articles_feed_id", "articles", ["feed_id"]),
    ("ix_articles_user_published", "articles", ["user_id", "published_date"]),
    ("ix_articles_user_category", "articles", ["user_id", "category_id"]),
]

# (name, table, columns)
UNIQUE_INDEXES = [
    ("idx_user_newspaper_date", "newspapers", ["user_id", "date"]),
]
UNIQUE_CONSTRAINTS = [
    ("uq_user_article", "saved_articles", ["user_id", "article_id"]),
    ("uq_user_tag_name", "tags", ["user_id", "name"]),
]


def _has_duplicates(table: str, columns: list[str]) -> bool:
    cols = ", ".join(columns)
    row = (
        op.get_bind()
        .execute(
            sa.text(
                f"SELECT 1 FROM {table} GROUP BY {cols} HAVING COUNT(*) > 1 LIMIT 1"
            )
        )
        .first()
    )
    return row is not None


def _skip_duplicates(name: str, table: str, columns: list[str]) -> bool:
    """Rows are never deleted: with duplicates the uniqueness is left out."""
    if not _has_duplicates(table, columns):
        return False
    logger.warning(
        "%s has rows with the same %s; %s is not created",
        table,
        ", ".join(columns),
        name,
    )
    return True


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())

    for table, column, type_, default in NOT_NULL_COLUMNS:
        op.execute(
            sa.text(f"UPDATE {table} SET {column} = {default} WHERE {column} IS NULL")
        )
        op.alter_column(
            table,
            column,
            existing_type=type_,
            nullable=False,
            server_default=sa.text(default),
        )

    existing_indexes = {
        index["name"]
        for table in {t for _, t, _ in INDEXES + UNIQUE_INDEXES}
        for index in inspector.get_indexes(table)
    }
    for name, table, columns in INDEXES:
        if name not in existing_indexes:
            op.create_index(name, table, columns, unique=False)
    for name, table, columns in UNIQUE_INDEXES:
        if name not in existing_indexes and not _skip_duplicates(name, table, columns):
            op.create_index(name, table, columns, unique=True)

    for name, table, columns in UNIQUE_CONSTRAINTS:
        existing = {uc["name"] for uc in inspector.get_unique_constraints(table)}
        if name not in existing and not _skip_duplicates(name, table, columns):
            op.create_unique_constraint(name, table, columns)


def downgrade() -> None:
    # The 1.9 schema built by the migrations already has everything upgrade() adds,
    # so going back to it leaves the schema as it is.
    pass
