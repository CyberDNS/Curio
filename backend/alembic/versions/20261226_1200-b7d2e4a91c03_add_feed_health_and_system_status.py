"""Add feed health, system status and the operator flag

Revision ID: b7d2e4a91c03
Revises: b7e2c4d91a3f
Create Date: 2026-12-26 12:00:00.000000

"""

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision = "b7d2e4a91c03"
down_revision = "b7e2c4d91a3f"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("feeds", sa.Column("last_error", sa.String(), nullable=True))
    op.add_column("feeds", sa.Column("last_error_at", sa.DateTime(), nullable=True))
    op.add_column("feeds", sa.Column("failing_since", sa.DateTime(), nullable=True))

    op.add_column(
        "users",
        sa.Column(
            "is_operator", sa.Boolean(), nullable=False, server_default=sa.false()
        ),
    )

    op.create_table(
        "system_status",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("ai_last_success_at", sa.DateTime(), nullable=True),
        sa.Column("ai_last_error_kind", sa.String(), nullable=True),
        sa.Column("ai_last_error_at", sa.DateTime(), nullable=True),
        sa.Column("ai_failing_since", sa.DateTime(), nullable=True),
        sa.Column("storage_full_since", sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )


def downgrade() -> None:
    op.drop_table("system_status")
    op.drop_column("users", "is_operator")
    op.drop_column("feeds", "failing_since")
    op.drop_column("feeds", "last_error_at")
    op.drop_column("feeds", "last_error")
