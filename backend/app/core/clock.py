"""The clock for database timestamps."""

from datetime import UTC, datetime


def utcnow() -> datetime:
    """The current UTC time without a timezone, as the DateTime columns store it."""
    return datetime.now(UTC).replace(tzinfo=None)
