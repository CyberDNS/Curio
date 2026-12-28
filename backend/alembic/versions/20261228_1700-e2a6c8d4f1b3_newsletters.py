"""Newsletters: personal address tokens, newsletter sources, held emails

A reader's newsletter token starts empty and is made on first use. Newsletter
sources are feeds of the source type "newsletter" with a mode and the
sender's unsubscribe link. Emails from senders not approved yet wait in
held_emails. An issue that is one long text keeps its sanitised HTML. The
mailbox state joins the AI and storage state in system_status.

Revision ID: e2a6c8d4f1b3
Revises: d5f8b2c4e6a1
Create Date: 2026-12-28 17:00:00.000000

"""

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision = "e2a6c8d4f1b3"
down_revision = "d5f8b2c4e6a1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("newsletter_token", sa.String(), nullable=True))
    op.create_index(
        "ix_users_newsletter_token", "users", ["newsletter_token"], unique=True
    )
    op.add_column("feeds", sa.Column("newsletter_mode", sa.String(), nullable=True))
    op.add_column("feeds", sa.Column("unsubscribe_url", sa.String(), nullable=True))
    op.add_column("articles", sa.Column("newsletter_html", sa.Text(), nullable=True))
    for column in (
        "mailbox_last_success_at",
        "mailbox_last_error_at",
        "mailbox_failing_since",
    ):
        op.add_column("system_status", sa.Column(column, sa.DateTime(), nullable=True))
    op.add_column(
        "system_status",
        sa.Column("mailbox_last_error_kind", sa.String(), nullable=True),
    )
    op.create_table(
        "held_emails",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("sender", sa.String(), nullable=False),
        sa.Column("sender_name", sa.String(), nullable=True),
        sa.Column("subject", sa.String(), nullable=True),
        sa.Column("sent_at", sa.DateTime(), nullable=True),
        sa.Column("message_key", sa.String(), nullable=False),
        sa.Column("raw", sa.LargeBinary(), nullable=False),
        sa.Column("received_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "user_id", "message_key", name="uq_held_emails_user_message"
        ),
    )
    op.create_index("ix_held_emails_id", "held_emails", ["id"])
    op.create_index("ix_held_emails_user_id", "held_emails", ["user_id"])
    op.create_index("ix_held_emails_sender", "held_emails", ["sender"])
    op.create_index("ix_held_emails_received_at", "held_emails", ["received_at"])


def downgrade() -> None:
    op.drop_table("held_emails")
    for column in (
        "mailbox_last_error_kind",
        "mailbox_failing_since",
        "mailbox_last_error_at",
        "mailbox_last_success_at",
    ):
        op.drop_column("system_status", column)
    op.drop_column("articles", "newsletter_html")
    op.drop_column("feeds", "unsubscribe_url")
    op.drop_column("feeds", "newsletter_mode")
    op.drop_index("ix_users_newsletter_token", table_name="users")
    op.drop_column("users", "newsletter_token")
