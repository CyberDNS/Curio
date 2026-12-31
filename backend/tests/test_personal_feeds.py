"""A reader's personal feed address for a paid source: a secret of theirs.

The address holds a token. It must appear in no log line and no API answer
except in a shortened form, and its articles reach no other reader, also not
indirectly (stories, related articles, the newspaper, saved articles).
"""

import json
import logging
from unittest.mock import patch

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core import secret_redaction
from app.core.auth import create_access_token
from app.core.clock import utcnow
from app.core.config import settings
from app.core.database import get_db
from app.main import app  # Sets up logging now, before caplog attaches
from app.models.article import Article
from app.models.category import Category
from app.models.feed import Feed
from app.models.user import User
from app.services import feed_repair
from app.services.duplicate_detector import DuplicateDetector
from app.services.newspaper_generator import NewspaperGenerator
from app.services.rss_fetcher import RSSFetcher
from tests.discovery_web import requested_url

TOKEN = "s3cr3t-T0KEN-4242"
PERSONAL_URL = f"https://paper.example/feed?token={TOKEN}"
MOVED_URL = f"https://paper.example/feed/v2?token={TOKEN}"
PUBLIC_URL = "https://paper.example/public.xml"
BOB_URL = "https://other.example/rss"
SHORT = "paper.example · personal address"

FUSION_LINK = f"https://paper.example/a/fusion?token={TOKEN}"
PERSONAL_TITLES = ["Fusion reactor breakthrough", "Private budget scoop"]


def rss(items: list[tuple[str, str]]) -> str:
    entries = "".join(
        f"<item><title>{title}</title><link>{link.replace('&', '&amp;')}</link>"
        f"<description>Text</description></item>"
        for title, link in items
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel>'
        f"<title>Paper</title><link>https://paper.example</link>{entries}"
        "</channel></rss>"
    )


PERSONAL_XML = rss(
    [
        (PERSONAL_TITLES[0], FUSION_LINK),
        (PERSONAL_TITLES[1], f"https://paper.example/a/budget?token={TOKEN}"),
    ]
)
BOB_XML = rss([("Fusion reactor news", "https://other.example/fusion")])
PUBLIC_XML = rss([("Public teaser", "https://paper.example/a/public")])


class Web:
    """A fake web; the personal feed moved permanently, or fails."""

    def __init__(self):
        self.personal = "moved"  # moved, error, down
        self.requests: list[str] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        url = requested_url(request)
        self.requests.append(url)
        if url == PERSONAL_URL and self.personal == "moved":
            return httpx.Response(301, headers={"location": MOVED_URL})
        if url in (PERSONAL_URL, MOVED_URL):
            if self.personal == "down":
                raise httpx.ConnectError(f"could not reach {url}", request=request)
            if self.personal == "error":
                return httpx.Response(500, text=f"failed for {url}")
            return httpx.Response(200, text=PERSONAL_XML)
        if url == BOB_URL:
            return httpx.Response(200, text=BOB_XML)
        if url == PUBLIC_URL:
            return httpx.Response(200, text=PUBLIC_XML)
        return httpx.Response(404)

    def patch(self):
        real_client = httpx.AsyncClient

        def factory(*args, **kwargs):
            kwargs["transport"] = httpx.MockTransport(self.handler)
            return real_client(*args, **kwargs)

        return patch("app.services.rss_fetcher.httpx.AsyncClient", side_effect=factory)


@pytest.fixture(autouse=True)
def hosts(fake_dns, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "MEDIA_ROOT", str(tmp_path))
    for host in ("paper.example", "other.example"):
        fake_dns[host] = ["93.184.216.34"]


@pytest.fixture
def web():
    return Web()


@pytest.fixture
def bob(db_session):
    """The other reader, and an administrator: he sees nothing of it either."""
    user = User(email="bob@example.com", sub="sub-bob", name="Bob", is_admin=True)
    db_session.add(user)
    db_session.commit()
    return user


@pytest.fixture
def alice(db_session, bob):
    user = User(email="alice@example.com", sub="sub-alice", name="Alice")
    db_session.add(user)
    db_session.commit()
    return user


def client_for(db_session, user) -> TestClient:
    app.dependency_overrides[get_db] = lambda: db_session
    c = TestClient(app, raise_server_exceptions=False)
    c.cookies.set("auth_token", create_access_token(data={"sub": user.id}))
    return c


@pytest.fixture(autouse=True)
def clear_overrides():
    yield
    app.dependency_overrides.clear()


def add_personal(c: TestClient, url: str = PERSONAL_URL) -> dict:
    response = c.post(
        "/api/feeds/",
        json={"url": url, "is_personal": True, "source_title": "Paper"},
    )
    assert response.status_code == 200, response.text
    return response.json()


async def fetch(db_session, web: Web) -> None:
    with web.patch():
        await RSSFetcher(db_session).fetch_all_feeds()


def no_token_in_logs(caplog) -> None:
    for record in caplog.records:
        assert TOKEN not in record.getMessage(), record.getMessage()
        assert TOKEN not in (record.exc_text or "")
    assert TOKEN not in caplog.text


class TestApi:
    def test_address_is_shortened_in_every_answer(self, db_session, alice):
        c = client_for(db_session, alice)
        created = add_personal(c)
        assert created["url"] == SHORT
        assert created["is_personal"] is True
        assert created["is_subscribed"] is True
        assert TOKEN not in c.get("/api/feeds/").text
        assert TOKEN not in c.get(f"/api/feeds/{created['id']}").text
        # Stored as entered, for fetching
        assert db_session.get(Feed, created["id"]).url == PERSONAL_URL

    def test_renewing_the_address(self, db_session, alice):
        c = client_for(db_session, alice)
        feed_id = add_personal(c)["id"]
        feed = db_session.get(Feed, feed_id)
        feed.last_error = "HTTP 401"
        feed.failing_since = utcnow()
        db_session.commit()
        new_url = "https://paper.example/feed?token=renewed-T0KEN-99"
        response = c.put(f"/api/feeds/{feed_id}", json={"url": new_url})
        assert response.status_code == 200
        assert response.json()["url"] == SHORT
        assert "renewed" not in response.text
        db_session.refresh(feed)
        assert feed.url == new_url
        assert feed.last_error is None and feed.failing_since is None

    def test_shortened_form_is_not_taken_as_an_address(self, db_session, alice):
        c = client_for(db_session, alice)
        feed_id = add_personal(c)["id"]
        response = c.put(f"/api/feeds/{feed_id}", json={"url": SHORT})
        assert response.status_code == 400
        assert db_session.get(Feed, feed_id).url == PERSONAL_URL

    def test_needs_a_full_web_address(self, db_session, alice):
        c = client_for(db_session, alice)
        response = c.post(
            "/api/feeds/", json={"url": "paper.example/feed", "is_personal": True}
        )
        assert response.status_code == 400

    def test_subscription_ends_only_by_removing_it(self, db_session, alice):
        c = client_for(db_session, alice)
        feed_id = add_personal(c)["id"]
        response = c.put(f"/api/feeds/{feed_id}", json={"is_subscribed": False})
        assert response.status_code == 400

    def test_site_feed_stays_subscribed_with_the_personal_address(
        self, db_session, alice
    ):
        c = client_for(db_session, alice)
        public = c.post("/api/feeds/", json={"url": PUBLIC_URL}).json()
        feed_id = add_personal(c)["id"]
        response = c.put(f"/api/feeds/{public['id']}", json={"is_subscribed": False})
        assert response.status_code == 400
        assert db_session.get(Feed, public["id"]).is_subscribed is True
        c.delete(f"/api/feeds/{feed_id}")
        response = c.put(f"/api/feeds/{public['id']}", json={"is_subscribed": False})
        assert response.status_code == 200

    def test_feed_subscribed_before_stays_after_removal(self, db_session, alice):
        c = client_for(db_session, alice)
        public = c.post("/api/feeds/", json={"url": PUBLIC_URL}).json()
        c.put(f"/api/feeds/{public['id']}", json={"is_subscribed": True})
        other = c.post("/api/feeds/", json={"url": "https://www.paper.example/y"})
        other_id = other.json()["id"]
        feed_id = add_personal(c)["id"]
        assert c.delete(f"/api/feeds/{feed_id}").status_code == 200
        db_session.expire_all()
        assert db_session.get(Feed, public["id"]).is_subscribed is True
        assert db_session.get(Feed, other_id).is_subscribed is False

    def test_second_personal_address_keeps_the_site_covered(self, db_session, alice):
        c = client_for(db_session, alice)
        public = c.post("/api/feeds/", json={"url": PUBLIC_URL}).json()
        first = add_personal(c)["id"]
        second = c.post(
            "/api/feeds/",
            json={
                "url": "https://paper.example/f/other-token.xml",
                "is_personal": True,
            },
        )
        assert second.status_code == 200
        c.delete(f"/api/feeds/{first}")
        db_session.expire_all()
        assert db_session.get(Feed, public["id"]).is_subscribed is True
        c.delete(f"/api/feeds/{second.json()['id']}")
        db_session.expire_all()
        assert db_session.get(Feed, public["id"]).is_subscribed is False

    def test_never_searched_for_a_replacement(self, db_session, alice):
        c = client_for(db_session, alice)
        feed_id = add_personal(c)["id"]
        feed = db_session.get(Feed, feed_id)
        feed.failing_since = utcnow().replace(year=2020)
        feed.suggested_url = "https://paper.example/public.xml"
        db_session.commit()
        assert c.post(f"/api/feeds/{feed_id}/rediscover").status_code == 400
        assert c.post(f"/api/feeds/{feed_id}/accept-suggestion").status_code == 400
        assert "public.xml" not in c.get("/api/feeds/").text

    @pytest.mark.asyncio
    async def test_repair_skips_personal_feeds(self, db_session, alice):
        c = client_for(db_session, alice)
        feed_id = add_personal(c)["id"]
        db_session.get(Feed, feed_id).failing_since = utcnow().replace(year=2020)
        db_session.commit()
        with patch.object(feed_repair, "discover_sources") as search:
            assert await feed_repair.repair_failing_feeds(db_session) == 0
        search.assert_not_called()

    def test_site_counts_as_subscribed_while_it_exists(self, db_session, alice):
        c = client_for(db_session, alice)
        public = c.post("/api/feeds/", json={"url": PUBLIC_URL}).json()
        assert public["is_subscribed"] is False
        feed_id = add_personal(c)["id"]
        assert db_session.get(Feed, public["id"]).is_subscribed is True
        # A feed of the site added later is subscribed too
        later = c.post("/api/feeds/", json={"url": "https://www.paper.example/x"})
        assert later.json()["is_subscribed"] is True

        assert c.delete(f"/api/feeds/{feed_id}").status_code == 200
        assert db_session.get(Feed, public["id"]).is_subscribed is False


class TestFetching:
    @pytest.mark.asyncio
    async def test_token_in_no_log_line(self, db_session, alice, web, caplog):
        caplog.set_level(logging.DEBUG)
        # Even when the HTTP client logs every request with its address
        caplog.set_level(logging.DEBUG, logger="httpx")
        c = client_for(db_session, alice)
        feed_id = add_personal(c)["id"]

        await fetch(db_session, web)  # moved permanently
        feed = db_session.get(Feed, feed_id)
        assert feed.url == MOVED_URL
        assert feed.last_error is None
        web.personal = "down"
        await fetch(db_session, web)
        assert feed.last_error and TOKEN not in feed.last_error
        web.personal = "error"
        await fetch(db_session, web)
        assert feed.last_error == "HTTP 500"
        # The fetch endpoint names the source, not the address
        with web.patch():
            answer = c.post(f"/api/actions/fetch-feeds?feed_id={feed_id}")
        assert TOKEN not in answer.text

        assert any(r.levelno >= logging.ERROR for r in caplog.records)
        assert any(r.name == "httpx" for r in caplog.records)
        # The HTTP client and the error lines met the address: masked
        assert any(
            secret_redaction.PART_MASK in r.getMessage()
            or secret_redaction.MASK in r.getMessage()
            for r in caplog.records
        )
        no_token_in_logs(caplog)
        assert TOKEN not in c.get("/api/feeds/").text

    @pytest.mark.asyncio
    async def test_never_grouped_with_another_readers_feed(
        self, db_session, alice, bob, web
    ):
        web.personal = "ok"
        add_personal(client_for(db_session, alice))
        # Bob happens to have the same address as an ordinary feed
        db_session.add(Feed(user_id=bob.id, url=PERSONAL_URL, title="Same"))
        db_session.commit()
        await fetch(db_session, web)
        assert web.requests.count(PERSONAL_URL) == 2
        alice_ids = {
            a.feed_id for a in db_session.query(Article).filter_by(user_id=alice.id)
        }
        assert len(alice_ids) == 1
        feed = db_session.get(Feed, alice_ids.pop())
        assert feed.user_id == alice.id and feed.is_personal

    def test_redaction_masks_the_address_and_its_parts(self):
        secret_redaction.set_secret_urls([PERSONAL_URL])
        text = f"GET {PERSONAL_URL} then http://1.2.3.4/feed?token={TOKEN}"
        masked = secret_redaction.redact(text)
        assert TOKEN not in masked
        assert secret_redaction.MASK in masked


def _process(db_session, user, category, score=0.9, paywalled=False):
    """Make the reader's articles rated, as the AI would have."""
    for article in db_session.query(Article).filter_by(user_id=user.id):
        article.summary = "Summary"
        article.published_date = utcnow()
        article.relevance_score = score
        article.category_id = category.id
        article.paywalled = paywalled
        article.title_embedding = json.dumps([1.0, 0.0, 0.0])
        article.subject_en = "A fusion reactor reached a milestone"
    db_session.commit()


class TestOtherReaders:
    @pytest.mark.asyncio
    async def test_second_reader_sees_nothing_of_it(
        self, db_session, alice, bob, web, caplog
    ):
        caplog.set_level(logging.DEBUG)
        web.personal = "ok"
        a = client_for(db_session, alice)
        add_personal(a)
        db_session.add(Feed(user_id=bob.id, url=BOB_URL, title="Other"))
        db_session.commit()
        await fetch(db_session, web)

        a_cat = Category(user_id=alice.id, name="Science", slug="a-science")
        b_cat = Category(user_id=bob.id, name="Science", slug="b-science")
        db_session.add_all([a_cat, b_cat])
        db_session.commit()
        # Paywalled at the source, and about the same subject as Bob's article
        _process(db_session, alice, a_cat, paywalled=True)
        _process(db_session, bob, b_cat, score=0.95)

        alice_articles = db_session.query(Article).filter_by(user_id=alice.id).all()
        assert {x.title for x in alice_articles} == set(PERSONAL_TITLES)
        [bob_article] = db_session.query(Article).filter_by(user_id=bob.id).all()
        alice_ids = {x.id for x in alice_articles}

        # Stories: the same subject never joins another reader's article
        detector = DuplicateDetector(db_session)
        assert detector.find_similar_articles(bob_article, days_back=7) == []
        with patch.object(detector, "embedding_model", "test-model"):
            assert await detector.process_article_for_duplicates(bob_article) is None
        db_session.refresh(bob_article)
        assert bob_article.duplicate_of_id is None

        # Newspapers, with "Beside your interests" picks
        generator = NewspaperGenerator(db_session)
        with patch(
            "app.services.downvote_handler.create_chat_client",
            side_effect=AssertionError("no AI"),
        ):
            await generator.generate_newspaper_for_user(alice.id)
            bob_paper = await generator.generate_newspaper_for_user(bob.id)
        structure = json.dumps(bob_paper.structure)
        for article_id in alice_ids:
            assert f" {article_id}," not in structure.replace("[", " ")
            assert f" {article_id}]" not in structure.replace("[", " ")

        b = client_for(db_session, bob)
        [a_feed] = db_session.query(Feed).filter_by(user_id=alice.id).all()
        some_alice_id = min(alice_ids)
        answers = [
            b.get(path)
            for path in (
                "/api/articles/",
                "/api/articles/?limit=500&include_duplicates=true",
                "/api/articles/unread-counts",
                "/api/articles/learned-subjects",
                f"/api/articles/{bob_article.id}",
                f"/api/articles/{bob_article.id}/related",
                f"/api/articles/{some_alice_id}",
                f"/api/articles/{some_alice_id}/related",
                f"/api/articles/{some_alice_id}/reading",
                "/api/newspapers/today",
                "/api/newspapers/history",
                "/api/newspapers/dates",
                f"/api/newspapers/{bob_paper.id}/articles",
                "/api/saved-articles/",
                f"/api/saved-articles/check/{some_alice_id}",
                "/api/status",
                "/api/admin/users",
                "/api/admin/ai-limit",
                "/api/feeds/",
                f"/api/feeds/{a_feed.id}",
                "/api/feeds/worth-subscribing",
                "/api/learned",
                "/api/categories/",
                "/api/tags/",
                "/api/auth/me",
            )
        ]
        answers.append(
            b.post("/api/saved-articles/", json={"article_id": some_alice_id})
        )
        for answer in answers:
            assert answer.status_code < 500, (answer.url, answer.text)
            assert TOKEN not in answer.text, answer.url
            assert "paper.example" not in answer.text, answer.url
            for title in PERSONAL_TITLES:
                assert title not in answer.text, answer.url
        assert b.get(f"/api/articles/{some_alice_id}").status_code == 404
        assert b.get("/api/newspapers/today").status_code == 200
        assert "Fusion reactor news" in b.get("/api/articles/").text

        # The owner sees them, without a paywall mark, and the subscription
        own = a.get("/api/articles/?limit=500").json()
        mine = [x for x in own if x["id"] in alice_ids]
        assert len(mine) == 2
        assert all(x["is_paywalled"] is False for x in mine)
        feeds = a.get("/api/feeds/").json()
        assert [(f["url"], f["is_subscribed"]) for f in feeds] == [(SHORT, True)]
        assert a.get("/api/feeds/worth-subscribing").json() is None

        no_token_in_logs(caplog)

    @pytest.mark.asyncio
    async def test_removed_feed_keeps_its_articles_with_their_reader(
        self, db_session, alice, bob, web
    ):
        web.personal = "ok"
        a = client_for(db_session, alice)
        feed_id = add_personal(a)["id"]
        await fetch(db_session, web)
        assert a.delete(f"/api/feeds/{feed_id}").status_code == 200
        kept = db_session.query(Article).filter(Article.link == FUSION_LINK).all()
        assert [(x.user_id, x.feed_id) for x in kept] == [(alice.id, None)]
