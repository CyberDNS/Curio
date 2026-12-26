"""Store publication times in UTC

Revision ID: c3a8f1d5e2b7
Revises: c4a8e1f2b9d5
Create Date: 2026-12-26 13:00:00.000000

Publication times used to reach PostgreSQL with their timezone, so PostgreSQL
stored them in the session's timezone, which is the database's own one. This
converts them from that timezone to UTC, with the offset that was valid at each
time (summer or winter). The migration connection does not pin a timezone, so it
sees the same one the app's sessions had. On a database in UTC nothing changes.
"""

from alembic import op

# revision identifiers, used by Alembic.
revision = "c3a8f1d5e2b7"
down_revision = "c4a8e1f2b9d5"
branch_labels = None
depends_on = None

# timestamp AT TIME ZONE zone reads the value as local time in zone;
# timestamptz AT TIME ZONE zone gives the local time in zone without a timezone
TO_UTC = (
    "(published_date AT TIME ZONE current_setting('TimeZone')) AT TIME ZONE 'UTC'"
)
FROM_UTC = (
    "(published_date AT TIME ZONE 'UTC') AT TIME ZONE current_setting('TimeZone')"
)


def _convert(expression: str) -> None:
    if op.get_bind().dialect.name != "postgresql":
        return  # only PostgreSQL converted the times; SQLite serves the tests
    op.execute(
        f"UPDATE articles SET published_date = {expression} "
        f"WHERE published_date IS NOT NULL AND {expression} <> published_date"
    )


def upgrade() -> None:
    _convert(TO_UTC)


def downgrade() -> None:
    _convert(FROM_UTC)
