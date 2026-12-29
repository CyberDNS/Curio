"""The All page finds articles again by what the reader did with them.

Two readers have their own copies of the same links. Each state filter shows
only the signed-in reader's own state.
"""

from datetime import UTC, datetime

import pytest

from app.core.auth import create_access_token
from app.models.article import Article
from app.models.feed import Feed
from app.models.saved_article import SavedArticle
from app.models.user import User

LINKS = ["dismissed", "opened", "saved", "downvoted", "untouched", "waiting"]


def _headers(user: User) -> dict:
    return {"Authorization": f"Bearer {create_access_token(data={'sub': user.id})}"}


def _copies(db, user: User) -> dict[str, Article]:
    feed = Feed(user_id=user.id, url=f"https://news.example/{user.id}.xml", title="N")
    db.add(feed)
    db.flush()
    articles = {}
    for name in LINKS:
        article = Article(
            user_id=user.id,
            feed_id=feed.id,
            title=name,
            link=f"https://news.example/{name}",
            published_date=datetime.now(UTC),
            summary=None if name == "waiting" else "rated",
            relevance_score=0.7,
        )
        db.add(article)
        articles[name] = article
    db.commit()
    return articles


@pytest.fixture
def reader_b(db_session) -> User:
    user = User(email="b@example.com", sub="oauth_b", name="B", is_active=True)
    db_session.add(user)
    db_session.commit()
    return user


@pytest.fixture
def copies(db_session, test_user, reader_b):
    return _copies(db_session, test_user), _copies(db_session, reader_b)


def _titles(client, user, state):
    response = client.get(
        "/api/articles/", params={"state": state}, headers=_headers(user)
    )
    assert response.status_code == 200, response.text
    return sorted(a["title"] for a in response.json())


def test_each_state_shows_only_what_this_reader_did(
    client, db_session, test_user, reader_b, copies
):
    a, _b = copies
    headers = _headers(test_user)

    # A dismisses one article and opens another, through the API
    response = client.put(
        f"/api/articles/{a['dismissed'].id}",
        json={"is_dismissed": True},
        headers=headers,
    )
    assert response.status_code == 200
    assert (
        client.post(f"/api/articles/{a['opened'].id}/open", headers=headers).status_code
        == 200
    )
    db_session.add(SavedArticle(user_id=test_user.id, article_id=a["saved"].id))
    a["downvoted"].user_vote = -1
    db_session.commit()

    assert _titles(client, test_user, "dismissed") == ["dismissed"]
    assert _titles(client, test_user, "opened") == ["opened"]
    assert _titles(client, test_user, "saved") == ["saved"]
    assert _titles(client, test_user, "downvoted") == ["downvoted"]
    assert _titles(client, test_user, "waiting") == ["waiting"]
    assert _titles(client, test_user, "not_seen") == [
        "downvoted",
        "saved",
        "untouched",
        "waiting",
    ]

    # B has copies of the same links, and did nothing with them
    for state in ("dismissed", "opened", "saved", "downvoted"):
        assert _titles(client, reader_b, state) == []
    assert len(_titles(client, reader_b, "not_seen")) == len(LINKS)


def test_counts_are_the_readers_own(client, db_session, test_user, reader_b, copies):
    a, b = copies
    a["dismissed"].is_dismissed = True
    a["opened"].opened_at = datetime.now(UTC)
    a["opened"].is_read = True
    b["saved"].is_dismissed = True
    db_session.add(SavedArticle(user_id=reader_b.id, article_id=b["saved"].id))
    db_session.commit()

    counts = client.get(
        "/api/articles/state-counts", headers=_headers(test_user)
    ).json()
    assert counts == {
        "all": len(LINKS),
        "not_seen": len(LINKS) - 2,
        "opened": 1,
        "dismissed": 1,
        "saved": 0,
        "downvoted": 0,
        "waiting": 1,
    }
    counts_b = client.get(
        "/api/articles/state-counts", headers=_headers(reader_b)
    ).json()
    assert counts_b["saved"] == 1
    assert counts_b["dismissed"] == 1
    assert counts_b["opened"] == 0


def test_seen_is_not_opened(client, db_session, test_user, reader_b, copies):
    """Scrolled past, marked read in bulk, or read before opening was
    recorded apart: seen, but not opened."""
    a, _b = copies
    headers = _headers(test_user)
    client.post(
        "/api/articles/mark-shown",
        json={"article_ids": [a["untouched"].id]},
        headers=headers,
    )
    client.post("/api/articles/mark-all-read", headers=headers)

    assert _titles(client, test_user, "opened") == []
    assert _titles(client, test_user, "not_seen") == []


def test_unknown_state_is_refused(client, test_user):
    response = client.get(
        "/api/articles/", params={"state": "selected"}, headers=_headers(test_user)
    )
    assert response.status_code == 422
