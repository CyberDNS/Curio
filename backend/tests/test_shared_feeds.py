"""Several users following the same feed address each get their own copies."""

from unittest.mock import patch

import httpx
import pytest

from app.core.auth import create_access_token
from app.core.config import settings
from app.models.article import Article
from app.models.category import Category
from app.models.feed import Feed
from app.models.saved_article import SavedArticle
from app.models.settings import UserSettings
from app.models.user import User
from app.services import llm_processor
from app.services.article_cleanup import ArticleCleanupService
from app.services.llm_processor import LLMProcessor
from app.services.rate_limiter import TokenBucketRateLimiter
from app.services.rss_fetcher import RSSFetcher
from tests.discovery_web import requested_url
from tests.test_per_user_processing import (
    categories_of,
    offered_category_ids,
    rate_with_first_offered_category,
    run,
    user_prompt,
)

FEED_URL = "https://news.example/feed.xml"
OTHER_URL = "https://other.example/rss"
IMAGE_URL = "https://img.example/photo.jpg"
JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01" + b"\x00" * 64

FEED_XML = f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>News</title><link>https://news.example</link>
<item><title>First</title><link>https://news.example/1</link>
<description>&lt;img src="{IMAGE_URL}"&gt;</description></item>
<item><title>Second</title><link>https://news.example/2</link>
<description>Plain</description></item>
</channel></rss>
"""


class Web:
    """A fake internet: feeds by URL, one image host; records every request."""

    def __init__(self, feeds: dict[str, tuple[int, str]]):
        self.feeds = feeds
        self.requests: list[str] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        host = request.headers.get("host", request.url.host)
        self.requests.append(f"{host}{request.url.path}")
        if host == "img.example":
            return httpx.Response(
                200, headers={"content-type": "image/jpeg"}, content=JPEG
            )
        status, body = self.feeds[requested_url(request)]
        return httpx.Response(status, text=body)

    def count(self, url: str) -> int:
        return self.requests.count(url.split("://", 1)[1])

    def patch(self):
        real_client = httpx.AsyncClient

        def factory(*args, **kwargs):
            kwargs["transport"] = httpx.MockTransport(self.handler)
            return real_client(*args, **kwargs)

        return patch("app.services.rss_fetcher.httpx.AsyncClient", side_effect=factory)


@pytest.fixture(autouse=True)
def media(tmp_path, monkeypatch, fake_dns):
    monkeypatch.setattr(settings, "MEDIA_ROOT", str(tmp_path))
    for host in ("img.example", "news.example", "other.example"):
        fake_dns[host] = ["93.184.216.34"]
    return tmp_path


@pytest.fixture(autouse=True)
def token_limit(monkeypatch):
    monkeypatch.setattr(
        llm_processor, "_shared_rate_limiter", TokenBucketRateLimiter(10_000_000)
    )


@pytest.fixture
def make_user(db_session):
    def make(name: str, interests: str, categories: list[str]) -> User:
        user = User(email=f"{name}@example.com", sub=f"sub-{name}", name=name)
        db_session.add(user)
        db_session.flush()
        db_session.add(
            UserSettings(user_id=user.id, key="llm_selection_prompt", value=interests)
        )
        for category in categories:
            db_session.add(
                Category(
                    user_id=user.id,
                    name=category,
                    slug=f"{name}-{category}".lower(),
                    description=f"{category} news",
                )
            )
        db_session.commit()
        return user

    return make


@pytest.fixture
def alice(make_user):
    return make_user("alice", "Alice likes astronomy", ["Space", "Science"])


@pytest.fixture
def bob(make_user):
    return make_user("bob", "Bob likes football", ["Sports"])


def add_feed(db_session, user: User, url: str = FEED_URL) -> Feed:
    feed = Feed(user_id=user.id, url=url, title="News", is_active=True)
    db_session.add(feed)
    db_session.commit()
    return feed


def articles_of(db_session, user: User) -> list[Article]:
    return (
        db_session.query(Article)
        .filter(Article.user_id == user.id)
        .order_by(Article.link)
        .all()
    )


async def test_both_users_get_the_articles_of_a_shared_address(db_session, alice, bob):
    alice_feed = add_feed(db_session, alice)
    bob_feed = add_feed(db_session, bob)
    web = Web({FEED_URL: (200, FEED_XML)})

    with web.patch():
        total = await RSSFetcher(db_session).fetch_all_feeds()

    assert total == 4
    assert web.count(FEED_URL) == 1
    for user, feed in ((alice, alice_feed), (bob, bob_feed)):
        copies = articles_of(db_session, user)
        assert [a.link for a in copies] == [
            "https://news.example/1",
            "https://news.example/2",
        ]
        assert {a.feed_id for a in copies} == {feed.id}
        db_session.refresh(feed)
        assert feed.last_fetched is not None and feed.last_error is None

    # One image file, used by both copies
    [alice_first, _] = articles_of(db_session, alice)
    [bob_first, _] = articles_of(db_session, bob)
    assert alice_first.image_urls == bob_first.image_urls
    assert alice_first.image_urls[0].startswith("/media/images/")
    assert web.count(IMAGE_URL) == 1


async def test_second_user_gets_articles_the_first_already_has(db_session, alice, bob):
    """Whichever feed is fetched first, the other user's feed still gets them."""
    add_feed(db_session, alice)
    web = Web({FEED_URL: (200, FEED_XML)})
    with web.patch():
        await RSSFetcher(db_session).fetch_all_feeds()
        bob_feed = add_feed(db_session, bob)
        result = await RSSFetcher(db_session).fetch_single_feed(bob_feed)
        # Refetching creates no further copies
        again = await RSSFetcher(db_session).fetch_all_feeds()

    assert result.new_articles == 2
    assert again == 0
    assert len(articles_of(db_session, alice)) == 2
    assert len(articles_of(db_session, bob)) == 2
    # The image was already stored: not downloaded again for bob's copy
    assert web.count(IMAGE_URL) == 1


async def test_shared_address_failure_is_recorded_on_every_feed(db_session, alice, bob):
    feeds = [add_feed(db_session, alice), add_feed(db_session, bob)]
    web = Web({FEED_URL: (503, "down")})

    with web.patch():
        results = await RSSFetcher(db_session)._fetch_feeds(feeds, None)

    assert [r.error for r in results] == ["HTTP 503", "HTTP 503"]
    assert web.count(FEED_URL) == 1
    for feed in feeds:
        db_session.refresh(feed)
        assert feed.last_error == "HTTP 503"
        assert feed.failing_since is not None
    assert db_session.query(Article).count() == 0


async def test_same_link_in_two_feeds_of_one_user_is_stored_once(
    db_session, alice, bob
):
    add_feed(db_session, alice)
    add_feed(db_session, alice, OTHER_URL)
    add_feed(db_session, bob, OTHER_URL)
    web = Web({FEED_URL: (200, FEED_XML), OTHER_URL: (200, FEED_XML)})

    with web.patch():
        total = await RSSFetcher(db_session).fetch_all_feeds()

    assert total == 4
    assert len(articles_of(db_session, alice)) == 2
    assert len(articles_of(db_session, bob)) == 2
    assert web.count(FEED_URL) == 1 and web.count(OTHER_URL) == 1


async def test_manual_fetch_of_one_user_creates_no_articles_for_another(
    db_session, alice, bob
):
    add_feed(db_session, alice)
    bob_feed = add_feed(db_session, bob)
    web = Web({FEED_URL: (200, FEED_XML)})

    with web.patch():
        total = await RSSFetcher(db_session).fetch_all_feeds(user_id=alice.id)

    assert total == 2
    assert len(articles_of(db_session, alice)) == 2
    assert articles_of(db_session, bob) == []
    db_session.refresh(bob_feed)
    assert bob_feed.last_fetched is None


async def test_each_copy_is_rated_with_its_users_interests(db_session, alice, bob):
    add_feed(db_session, alice)
    add_feed(db_session, bob)
    with Web({FEED_URL: (200, FEED_XML)}).patch():
        await RSSFetcher(db_session).fetch_all_feeds()
    alice_ids = {a.id for a in articles_of(db_session, alice)}

    processed, create = await run(
        LLMProcessor(db_session), rate_with_first_offered_category
    )

    assert processed == 4
    prompts = [c.kwargs for c in create.call_args_list]
    alice_prompts = [p for p in prompts if "Alice likes astronomy" in user_prompt(p)]
    bob_prompts = [p for p in prompts if "Bob likes football" in user_prompt(p)]
    assert len(alice_prompts) == 2 and len(bob_prompts) == 2
    for p in alice_prompts:
        assert set(offered_category_ids(p)) == categories_of(db_session, alice)
    for p in bob_prompts:
        assert set(offered_category_ids(p)) == categories_of(db_session, bob)
    for article in db_session.query(Article):
        db_session.refresh(article)
        expected = alice if article.id in alice_ids else bob
        assert article.category_id in categories_of(db_session, expected)


async def test_state_of_one_copy_leaves_the_other_untouched(
    db_session, client, alice, bob
):
    add_feed(db_session, alice)
    add_feed(db_session, bob)
    with Web({FEED_URL: (200, FEED_XML)}).patch():
        await RSSFetcher(db_session).fetch_all_feeds()
    alice_copy = articles_of(db_session, alice)[0]
    bob_copy = articles_of(db_session, bob)[0]
    client.cookies.set("auth_token", create_access_token(data={"sub": alice.id}))
    # The shared test app has no saved-articles router; mount it here
    from app.api.endpoints import saved_articles

    client.app.state.limiter = saved_articles.limiter
    client.app.include_router(saved_articles.router, prefix="/api/saved-articles")

    assert (
        client.put(f"/api/articles/{alice_copy.id}", json={"is_read": True})
    ).status_code == 200
    assert client.post(f"/api/articles/{alice_copy.id}/downvote").status_code == 200
    saved = client.post(
        "/api/saved-articles/",
        json={"article_id": alice_copy.id, "tag_names": ["space"]},
    )
    assert saved.status_code == 200, saved.text

    db_session.expire_all()
    assert alice_copy.is_read and alice_copy.user_vote == -1
    assert not bob_copy.is_read and bob_copy.user_vote == 0
    assert (
        db_session.query(SavedArticle)
        .filter(SavedArticle.article_id == bob_copy.id)
        .count()
        == 0
    )


async def test_cleaning_up_one_copy_keeps_a_shared_image(db_session, media, alice, bob):
    add_feed(db_session, alice)
    add_feed(db_session, bob)
    with Web({FEED_URL: (200, FEED_XML)}).patch():
        await RSSFetcher(db_session).fetch_all_feeds()
    alice_copy = articles_of(db_session, alice)[0]
    image = media / "images" / alice_copy.image_urls[0].rsplit("/", 1)[1]
    assert image.exists()

    urls = list(alice_copy.image_urls)
    db_session.delete(alice_copy)
    db_session.commit()
    ArticleCleanupService(db_session).cleanup_orphaned_images(urls)
    assert image.exists()

    bob_copy = articles_of(db_session, bob)[0]
    db_session.delete(bob_copy)
    db_session.commit()
    ArticleCleanupService(db_session).cleanup_orphaned_images(urls)
    assert not image.exists()


def test_constraint_allows_one_copy_per_user(db_session, alice, bob):
    alice_feed = add_feed(db_session, alice)
    bob_feed = add_feed(db_session, bob)
    fetcher = RSSFetcher(db_session)
    row = {"title": "T", "link": "https://news.example/1", "image_urls": []}

    assert fetcher._store_articles(alice_feed, [dict(row)]) == 1
    # A second copy for the same user is refused by the database, the others kept
    other = {**row, "link": "https://news.example/3"}
    assert fetcher._store_articles(alice_feed, [dict(row), other]) == 1
    assert fetcher._store_articles(bob_feed, [dict(row)]) == 1
    assert len(articles_of(db_session, alice)) == 2
    assert len(articles_of(db_session, bob)) == 1
