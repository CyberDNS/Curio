"""The clock for database timestamps."""

from datetime import UTC, datetime


def utcnow() -> datetime:
    """The current UTC time without a timezone, as the DateTime columns store it."""
    return datetime.now(UTC).replace(tzinfo=None)


def to_naive_utc(value: datetime) -> datetime:
    """A datetime as UTC without a timezone; a naive one is taken as UTC already."""
    if value.tzinfo is None:
        return value
    return value.astimezone(UTC).replace(tzinfo=None)


def as_utc(value: datetime) -> datetime:
    """A stored datetime marked as UTC, for sending it on; a naive one is UTC already."""
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)
