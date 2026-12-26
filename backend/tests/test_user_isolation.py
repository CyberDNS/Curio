"""Manual actions and id endpoints must only touch the signed-in user's data.

Each test has two users: user A (the signed-in one, `test_user`) and user B
(`other_user`). B's data must be unchanged after A calls an action.
"""

from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.endpoints import actions, settings
from app.core.auth import create_access_token
from app.core.database import get_db
from app.models.article import Article
from app.models.category import Category
from app.models.feed import Feed
from app.models.settings import UserSettings
from app.models.user import User
from app.services.llm_processor import LLMProcessor
from app.services.rss_fetcher import FeedDownload, RSSFetcher

B_IMAGE = "https://img.example.com/b.jpg"


@pytest.fixture
def other_user(db_session) -> User:
    user = User(email="b@example.com", sub="oauth_b", name="User B", is_active=True)
    db_session.add(user)
    db_session.commit()
    return user


@pytest.fixture
def other_category(db_session, other_user) -> Category:
    cat = Category(user_id=other_user.id, name="Sports", slug="sports", display_order=1)
    db_session.add(cat)
    db_session.commit()
    return cat


@pytest.fixture
def other_feed(db_session, other_user) -> Feed:
    feed = Feed(
        user_id=other_user.id,
        url="https://b.example.com/feed.xml",
        title="B feed",
        is_active=True,
    )
    db_session.add(feed)
    db_session.commit()
    return feed


def _article(user, feed, category, n, **kw):
    return Article(
        user_id=user.id,
        feed_id=feed.id,
        category_id=category.id,
        title=f"T{n}",
        link=f"https://example.com/{user.id}/{n}",
        published_date=datetime.now(UTC),
        **kw,
    )


@pytest.fixture
def b_article(db_session, other_user, other_feed, other_category) -> Article:
    """B's processed article with an external image."""
    art = _article(
        other_user,
        other_feed,
        other_category,
        1,
        summary="B summary",
        llm_title="B title",
        llm_summary="B llm",
        relevance_score=0.9,
        is_duplicate=True,
        image_urls=[B_IMAGE],
    )
    db_session.add(art)
    db_session.commit()
    return art


@pytest.fixture
def b_unprocessed(db_session, other_user, other_feed, other_category) -> Article:
    art = _article(other_user, other_feed, other_category, 2)
    db_session.add(art)
    db_session.commit()
    return art


@pytest.fixture
def a_unprocessed(db_session, test_user, test_feed, test_category) -> Article:
    art = _article(test_user, test_feed, test_category, 3, image_urls=[B_IMAGE])
    db_session.add(art)
    db_session.commit()
    return art


@pytest.fixture
def api(db_session, test_user) -> TestClient:
    app = FastAPI()
    app.state.limiter = actions.limiter
    app.include_router(actions.router, prefix="/api/actions")
    app.include_router(settings.router, prefix="/api/settings")
    app.dependency_overrides[get_db] = lambda: db_session
    c = TestClient(app, raise_server_exceptions=False)
    c.cookies.set("auth_token", create_access_token(data={"sub": test_user.id}))
    return c


@pytest.fixture(autouse=True)
def mock_llm_client():
    with patch("app.services.llm_processor.create_chat_client"):
        yield


def _snapshot(art: Article):
    return (
        art.summary,
        art.llm_title,
        art.llm_summary,
        art.relevance_score,
        art.is_duplicate,
        art.duplicate_of_id,
        art.image_urls,
        art.category_id,
    )


def test_regenerate_summaries_only_touches_own_articles(
    api, db_session, test_user, test_article, b_article
):
    before = _snapshot(b_article)
    with patch.object(
        LLMProcessor, "process_articles", new=AsyncMock(return_value=1)
    ) as proc:
        r = api.post("/api/actions/regenerate-summaries")
    assert r.status_code == 200
    db_session.refresh(b_article)
    db_session.refresh(test_article)
    assert _snapshot(b_article) == before
    assert test_article.summary is None  # A's was reset
    proc.assert_awaited_once()
    assert proc.await_args.args[0] == [test_article.id]
    assert proc.await_args.kwargs["user_id"] == test_user.id


def test_regenerate_summaries_foreign_category_is_404(
    api, db_session, test_article, b_article, other_category
):
    before_a, before_b = _snapshot(test_article), _snapshot(b_article)
    with patch.object(LLMProcessor, "process_articles", new=AsyncMock()) as proc:
        r = api.post(
            "/api/actions/regenerate-summaries",
            params={"category_id": other_category.id},
        )
    assert r.status_code == 404
    proc.assert_not_awaited()
    db_session.refresh(b_article)
    db_session.refresh(test_article)
    assert _snapshot(b_article) == before_b
    assert _snapshot(test_article) == before_a


def test_regenerate_summaries_own_category(
    api, db_session, test_category, test_article, b_article
):
    before = _snapshot(b_article)
    with patch.object(LLMProcessor, "process_articles", new=AsyncMock(return_value=1)):
        r = api.post(
            "/api/actions/regenerate-summaries",
            params={"category_id": test_category.id},
        )
    assert r.status_code == 200
    db_session.refresh(b_article)
    assert _snapshot(b_article) == before


def test_fetch_feeds_only_fetches_own_feeds(
    api, db_session, test_user, test_feed, other_feed
):
    fetched = []

    async def fake_download(self, url, days_back=None, client=None):
        fetched.append(url)
        return FeedDownload(httpx.Response(200), None, None, [])

    with patch.object(RSSFetcher, "_download_feed", new=fake_download):
        r = api.post("/api/actions/fetch-feeds")
    assert r.status_code == 200
    assert fetched == [test_feed.url]


def test_fetch_feeds_foreign_feed_is_404(api, other_feed):
    with patch.object(RSSFetcher, "_download_feed", new=AsyncMock()) as fetch:
        r = api.post("/api/actions/fetch-feeds", params={"feed_id": other_feed.id})
    assert r.status_code == 404
    fetch.assert_not_awaited()


def test_fetch_feeds_own_feed(api, test_feed, other_feed):
    fetched = []

    async def fake_download(self, url, days_back=None, client=None):
        fetched.append(url)
        return FeedDownload(httpx.Response(200), None, None, [])

    with patch.object(RSSFetcher, "_download_feed", new=fake_download):
        r = api.post("/api/actions/fetch-feeds", params={"feed_id": test_feed.id})
    assert r.status_code == 200
    assert fetched == [test_feed.url]


@pytest.mark.parametrize("days_back", [None, 7])
def test_process_articles_only_selects_own_articles(
    api, db_session, test_user, a_unprocessed, b_unprocessed, days_back
):
    params = {} if days_back is None else {"days_back": days_back}
    with patch.object(
        LLMProcessor, "process_articles", new=AsyncMock(return_value=1)
    ) as proc:
        r = api.post("/api/actions/process-articles", params=params)
    assert r.status_code == 200
    assert proc.await_args.kwargs["user_id"] == test_user.id
    ids = proc.await_args.kwargs["article_ids"]
    assert ids is None or ids == [a_unprocessed.id]
    db_session.refresh(b_unprocessed)
    assert b_unprocessed.summary is None


def test_reprocess_article_own(api, db_session, test_article, b_article):
    before = _snapshot(b_article)
    with patch.object(LLMProcessor, "process_articles", new=AsyncMock(return_value=1)):
        r = api.post(f"/api/actions/reprocess-article/{test_article.id}")
    assert r.status_code == 200
    db_session.refresh(b_article)
    db_session.refresh(test_article)
    assert _snapshot(b_article) == before
    assert test_article.summary is None


def test_reprocess_article_foreign_is_404(api, db_session, b_article):
    before = _snapshot(b_article)
    emb = b_article.title_embedding
    with patch.object(LLMProcessor, "process_articles", new=AsyncMock()) as proc:
        r = api.post(f"/api/actions/reprocess-article/{b_article.id}")
    assert r.status_code == 404
    proc.assert_not_awaited()
    db_session.refresh(b_article)
    assert _snapshot(b_article) == before
    assert b_article.title_embedding == emb


def test_run_full_update_only_fetches_own_feeds(
    api, db_session, test_user, test_feed, other_feed, b_article
):
    fetched = []

    async def fake_download(self, url, days_back=None, client=None):
        fetched.append(url)
        return FeedDownload(httpx.Response(200), None, None, [])

    before = _snapshot(b_article)
    with (
        patch.object(RSSFetcher, "_download_feed", new=fake_download),
        patch.object(
            LLMProcessor, "process_articles", new=AsyncMock(return_value=0)
        ) as proc,
        patch(
            "app.services.newspaper_generator.NewspaperGenerator.generate_newspaper_for_user",
            new=AsyncMock(),
        ) as gen,
    ):
        r = api.post("/api/actions/run-full-update")
    assert r.status_code == 200
    assert fetched == [test_feed.url]
    assert proc.await_args.kwargs["user_id"] == test_user.id
    assert gen.await_args.args[0] == test_user.id
    db_session.refresh(b_article)
    assert _snapshot(b_article) == before


def test_download_images_only_touches_own_articles(
    api, db_session, a_unprocessed, b_article
):
    before = _snapshot(b_article)
    downloaded = []

    async def fake_download(self, url, client):
        downloaded.append(url)
        return "/media/images/local.jpg"

    with patch.object(RSSFetcher, "_download_image", new=fake_download):
        r = api.post("/api/actions/download-article-images")
    assert r.status_code == 200
    assert r.json()["updated_count"] == 1
    assert downloaded == [B_IMAGE]  # only A's article
    db_session.refresh(b_article)
    db_session.refresh(a_unprocessed)
    assert _snapshot(b_article) == before
    assert a_unprocessed.image_urls == ["/media/images/local.jpg"]


def test_cleanup_action_is_gone(api, db_session, b_article):
    r = api.post("/api/actions/cleanup-old-articles")
    assert r.status_code in (404, 405)
    assert db_session.query(Article).filter(Article.id == b_article.id).count() == 1


def test_update_and_delete_setting_only_touch_own(
    api, db_session, test_user, other_user
):
    db_session.add_all(
        [
            UserSettings(user_id=other_user.id, key="k", value="b-value"),
            UserSettings(user_id=test_user.id, key="k", value="a-value"),
            UserSettings(user_id=other_user.id, key="only_b", value="b2"),
        ]
    )
    db_session.commit()

    assert api.put("/api/settings/k", json={"value": "new"}).status_code == 200
    b_k = db_session.query(UserSettings).filter_by(user_id=other_user.id, key="k")
    assert b_k.one().value == "b-value"

    # No setting of A's own with that key: 404, B's stays.
    assert api.put("/api/settings/only_b", json={"value": "x"}).status_code == 404
    assert api.delete("/api/settings/only_b").status_code == 404
    only_b = db_session.query(UserSettings).filter_by(
        user_id=other_user.id, key="only_b"
    )
    assert only_b.one().value == "b2"

    assert api.delete("/api/settings/k").status_code == 200
    db_session.expire_all()
    assert b_k.one().value == "b-value"
    assert (
        db_session.query(UserSettings).filter_by(user_id=test_user.id, key="k").count()
        == 0
    )
