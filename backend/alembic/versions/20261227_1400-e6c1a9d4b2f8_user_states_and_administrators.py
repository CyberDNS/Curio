"""User states, administrators and instance settings

A user is active, waiting for approval or deactivated instead of only active
or not. The operator flag becomes the administrator flag. Instance-wide
settings (who may sign up) get their own table.

Revision ID: e6c1a9d4b2f8
Revises: d5b9f2a3c7e1
Create Date: 2026-12-27 14:00:00.000000

"""

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision = "e6c1a9d4b2f8"
down_revision = "d5b9f2a3c7e1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column(
            "state",
            sa.String(length=20),
            nullable=False,
            server_default="active",
        ),
    )
    op.execute(
        "UPDATE users SET state = 'deactivated' WHERE is_active IS NOT NULL "
        "AND NOT is_active"
    )
    op.create_index(op.f("ix_users_state"), "users", ["state"], unique=False)
    with op.batch_alter_table("users") as batch:
        batch.drop_column("is_active")
        batch.alter_column("is_operator", new_column_name="is_admin")

    op.create_table(
        "instance_settings",
        sa.Column("key", sa.String(length=100), nullable=False),
        sa.Column("value", sa.Text(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint("key"),
    )


def downgrade() -> None:
    op.drop_table("instance_settings")
    with op.batch_alter_table("users") as batch:
        batch.alter_column("is_admin", new_column_name="is_operator")
        batch.add_column(sa.Column("is_active", sa.Boolean(), nullable=True))
    op.execute("UPDATE users SET is_active = (state = 'active')")
    op.drop_index(op.f("ix_users_state"), table_name="users")
    op.drop_column("users", "state")
