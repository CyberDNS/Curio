"""Times are stored as UTC without a timezone and sent with a UTC marker."""

from datetime import UTC, datetime, timedelta, timezone

import pytest

from app.models.article import Article
from app.services.rss_fetcher import RSSFetcher


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Sat, 15 Jun 2024 14:00:00 +0200", datetime(2024, 6, 15, 12, 0)),
        ("Wed, 15 Jan 2025 08:30:00 -0500", datetime(2025, 1, 15, 13, 30)),
        ("Wed, 15 Jan 2025 08:30:00 GMT", datetime(2025, 1, 15, 8, 30)),
        # No timezone: taken as UTC
        ("Wed, 15 Jan 2025 08:30:00 -0000", datetime(2025, 1, 15, 8, 30)),
        ("2025-01-15T08:30:00Z", datetime(2025, 1, 15, 8, 30)),
        ("2025-01-15T09:30:00+01:00", datetime(2025, 1, 15, 8, 30)),
        ("2025-01-15T08:30:00", datetime(2025, 1, 15, 8, 30)),
    ],
)
def test_feed_dates_become_naive_utc(db_session, raw, expected):
    parsed = RSSFetcher(db_session)._parse_date(raw)
    assert parsed == expected
    assert parsed.tzinfo is None


def test_unparseable_feed_date_is_none(db_session):
    assert RSSFetcher(db_session)._parse_date("yesterday") is None


def test_article_times_are_sent_as_utc(
    authenticated_client, db_session, test_user, test_feed, monkeypatch
):
    published = datetime(2025, 1, 15, 8, 30)
    article = Article(
        user_id=test_user.id,
        feed_id=test_feed.id,
        title="t",
        link="https://example.com/utc",
        published_date=published,
    )
    db_session.add(article)
    db_session.commit()

    detail = authenticated_client.get(f"/api/articles/{article.id}").json()
    assert detail["published_date"] == "2025-01-15T08:30:00Z"
    for field in ("created_at", "updated_at"):
        assert detail[field].endswith("Z")

    recent = datetime(2026, 1, 1, 12, 0)
    article.published_date = recent
    db_session.commit()
    monkeypatch.setattr(
        "app.api.endpoints.articles.utcnow", lambda: recent + timedelta(hours=1)
    )
    listed = authenticated_client.get("/api/articles/").json()
    assert [a["published_date"] for a in listed] == ["2026-01-01T12:00:00Z"]


def test_feed_times_are_sent_as_utc(authenticated_client, test_feed):
    feed = authenticated_client.get(f"/api/feeds/{test_feed.id}").json()
    assert feed["created_at"].endswith("Z")
    assert feed["updated_at"].endswith("Z")


def test_aware_times_are_sent_in_utc():
    from app.schemas.status import AIStatus

    berlin = timezone(timedelta(hours=1))
    status = AIStatus(
        failing=True, failing_since=datetime(2025, 1, 1, 9, tzinfo=berlin)
    )
    assert status.model_dump(mode="json")["failing_since"] == "2025-01-01T08:00:00Z"
    assert status.model_dump()["failing_since"].tzinfo == UTC
