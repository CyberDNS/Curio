"""
Pytest configuration and fixtures for Curio tests.
"""

from collections.abc import Generator
from datetime import UTC
from pathlib import Path

import pytest
from dotenv import load_dotenv
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

# The app reads its settings on import, so the test settings have to be there first.
load_dotenv(Path(__file__).parent.parent / ".env.test")

from app.core.auth import create_access_token
from app.core.database import Base, create_db_engine, get_db
from app.models.article import Article
from app.models.category import Category
from app.models.feed import Feed
from app.models.user import User

# Use in-memory SQLite database for tests
TEST_DATABASE_URL = "sqlite:///:memory:"


@pytest.fixture(scope="function")
def db_engine():
    """Create a test database engine."""
    # Set up like the app's database: foreign keys on, writes start a transaction
    engine = create_db_engine(TEST_DATABASE_URL, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    yield engine
    Base.metadata.drop_all(bind=engine)
    engine.dispose()


@pytest.fixture(scope="function")
def db_session(db_engine) -> Generator[Session]:
    """Create a test database session."""
    TestingSessionLocal = sessionmaker(
        autocommit=False, autoflush=False, bind=db_engine
    )
    session = TestingSessionLocal()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture(scope="function")
def test_app(db_session):
    """Create a FastAPI test app without lifespan events."""
    from fastapi import FastAPI

    from app.api.endpoints import (
        admin,
        articles,
        auth,
        categories,
        feeds,
        first_steps,
        learned,
        newspapers,
        status,
    )

    # Create app without lifespan to avoid event loop issues
    test_app = FastAPI(title="Curio - Test", version="1.0.0")

    # Include all routers
    test_app.include_router(auth.router, prefix="/api/auth", tags=["auth"])
    test_app.include_router(
        categories.router, prefix="/api/categories", tags=["categories"]
    )
    test_app.include_router(feeds.router, prefix="/api/feeds", tags=["feeds"])
    test_app.include_router(articles.router, prefix="/api/articles", tags=["articles"])
    test_app.include_router(
        newspapers.router, prefix="/api/newspapers", tags=["newspapers"]
    )
    test_app.include_router(status.router, prefix="/api/status", tags=["status"])
    test_app.include_router(admin.router, prefix="/api/admin", tags=["admin"])
    test_app.include_router(learned.router, prefix="/api/learned", tags=["learned"])
    test_app.include_router(
        first_steps.router, prefix="/api/first-steps", tags=["first-steps"]
    )

    # Add health endpoint for testing
    @test_app.get("/health")
    def health():
        return {"status": "ok"}

    # Override database dependency
    def override_get_db():
        try:
            yield db_session
        finally:
            pass

    test_app.dependency_overrides[get_db] = override_get_db

    return test_app


@pytest.fixture(scope="function")
def client(test_app) -> TestClient:
    """Create a test client without entering context manager."""
    return TestClient(test_app, raise_server_exceptions=False)


@pytest.fixture(scope="function")
def test_user(db_session) -> User:
    """Create a test user."""
    user = User(
        email="test@example.com", sub="test_oauth_123", name="Test User", is_active=True
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


@pytest.fixture(scope="function")
def auth_headers(test_user) -> dict:
    """Create authentication headers for test requests."""
    access_token = create_access_token(data={"sub": test_user.id})
    return {"Authorization": f"Bearer {access_token}"}


@pytest.fixture(scope="function")
def authenticated_client(client, test_user) -> TestClient:
    """Create an authenticated test client."""
    access_token = create_access_token(data={"sub": test_user.id})
    client.cookies.set("auth_token", access_token)
    return client


@pytest.fixture(scope="function")
def test_category(db_session, test_user) -> Category:
    """Create a test category."""
    category = Category(
        user_id=test_user.id,
        name="Technology",
        slug="technology",
        description="Tech news and updates",
        display_order=1,
        is_deleted=False,
    )
    db_session.add(category)
    db_session.commit()
    db_session.refresh(category)
    return category


@pytest.fixture(scope="function")
def test_feed(db_session, test_user) -> Feed:
    """Create a test feed."""
    feed = Feed(
        user_id=test_user.id,
        url="https://example.com/feed.xml",
        title="Example Feed",
        description="A test feed",
        is_active=True,
        source_title="Example News",
    )
    db_session.add(feed)
    db_session.commit()
    db_session.refresh(feed)
    return feed


@pytest.fixture(scope="function")
def test_article(db_session, test_user, test_feed, test_category) -> Article:
    """Create a test article."""
    from datetime import datetime

    article = Article(
        user_id=test_user.id,
        feed_id=test_feed.id,
        category_id=test_category.id,
        title="Test Article",
        link="https://example.com/article-1",
        description="This is a test article description",
        content="Full article content goes here",
        author="Test Author",
        published_date=datetime.now(UTC),
        llm_title="Enhanced Test Article",
        llm_subtitle="An AI-enhanced subtitle",
        llm_summary="AI-generated summary of the article",
        summary="Test summary",
        relevance_score=0.75,
        is_read=False,
    )
    db_session.add(article)
    db_session.commit()
    db_session.refresh(article)
    return article


@pytest.fixture(scope="function")
def multiple_articles(db_session, test_user, test_feed, test_category) -> list[Article]:
    """Create multiple test articles."""
    from datetime import datetime, timedelta

    articles = []
    for i in range(5):
        article = Article(
            user_id=test_user.id,
            feed_id=test_feed.id,
            category_id=test_category.id,
            title=f"Test Article {i + 1}",
            link=f"https://example.com/article-{i + 1}",
            description=f"Description for article {i + 1}",
            content=f"Content for article {i + 1}",
            published_date=datetime.now(UTC) - timedelta(hours=i),
            relevance_score=0.5 + (i * 0.1),
            is_read=False,
        )
        db_session.add(article)
        articles.append(article)

    db_session.commit()
    for article in articles:
        db_session.refresh(article)

    return articles


@pytest.fixture
def mock_openai_response():
    """Mock OpenAI API response."""
    return {
        "title": "Enhanced Article Title",
        "subtitle": "An engaging subtitle",
        "summary": "A comprehensive summary of the article content.",
        "category_id": 1,
        "relevance_score": 0.85,
    }


@pytest.fixture
def mock_rss_feed_data():
    """Mock RSS feed data."""
    return """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
    <channel>
        <title>Test Feed</title>
        <link>https://example.com</link>
        <description>A test RSS feed</description>
        <item>
            <title>Test Article 1</title>
            <link>https://example.com/article1</link>
            <description>Description of article 1</description>
            <pubDate>Mon, 01 Jan 2024 12:00:00 GMT</pubDate>
            <author>Test Author</author>
        </item>
        <item>
            <title>Test Article 2</title>
            <link>https://example.com/article2</link>
            <description>Description of article 2</description>
            <pubDate>Tue, 02 Jan 2024 12:00:00 GMT</pubDate>
        </item>
    </channel>
</rss>
"""


# Environment setup for tests
@pytest.fixture(autouse=True)
def setup_test_environment(monkeypatch):
    """Set up test environment variables."""
    test_env = {
        "OPENAI_API_KEY": "test_key_123",
        "SECRET_KEY": "test_secret_key_for_testing_only",
        "DEV_MODE": "true",  # Enable dev mode for testing
        "COOKIE_SECURE": "false",  # Disable secure cookies for tests
    }
    for key, value in test_env.items():
        monkeypatch.setenv(key, value)


@pytest.fixture(autouse=True)
def fresh_downvote_prototypes():
    """Every test starts without prototypes kept from another test's data."""
    from app.services import downvote_handler

    downvote_handler._prototype_cache.clear()
    yield
    downvote_handler._prototype_cache.clear()


PUBLIC_TEST_IP = "93.184.216.34"


@pytest.fixture(autouse=True)
def public_dns(monkeypatch):
    """No test uses real DNS: every host name resolves to one public address.

    fake_dns replaces this for tests that need particular answers.
    """
    import ipaddress

    from app.services import safe_fetch

    async def resolve(host: str, port: int):
        try:
            return [ipaddress.ip_address(host)]
        except ValueError:
            return [ipaddress.ip_address(PUBLIC_TEST_IP)]

    monkeypatch.setattr(safe_fetch, "resolve_host", resolve)


@pytest.fixture(autouse=True)
def no_real_page_reads(monkeypatch):
    """Polite page reads (article pages, robots.txt) never reach the network:
    every address answers 404 unless a test serves a fake web (discovery_web).

    The client class is taken now, so that tests patching httpx.AsyncClient
    for their feed requests do not answer the page reads as well.
    """
    import httpx

    from app.services import polite_fetch

    real_client = httpx.AsyncClient

    def not_found(request):
        return httpx.Response(404, content=b"Not found")

    monkeypatch.setattr(
        polite_fetch,
        "http_client",
        lambda: real_client(transport=httpx.MockTransport(not_found)),
    )


@pytest.fixture
def fake_dns(monkeypatch):
    """Replace DNS for the safe fetch (images, site search, news sitemaps): map host -> list of IP strings.

    IP literals resolve to themselves. A value may also be a list of such lists: each lookup then takes the next
    answer (to simulate DNS that changes between lookups). Unknown hosts fail.
    """
    import ipaddress
    import socket

    from app.services import safe_fetch

    records: dict[str, list] = {}

    async def resolve(host: str, port: int):
        try:
            return [ipaddress.ip_address(host)]
        except ValueError:
            pass
        try:
            answer = records[host]
        except KeyError:
            raise socket.gaierror(f"unknown host {host}")
        if answer and isinstance(answer[0], list):
            answer = answer.pop(0) if len(answer) > 1 else answer[0]
        return [ipaddress.ip_address(a) for a in answer]

    monkeypatch.setattr(safe_fetch, "resolve_host", resolve)
    return records


class SearchClock:
    """A clock for the spacing of topic searches: waiting moves it on at
    once, and remembers how long it waited."""

    def __init__(self):
        self.now = 1000.0
        self.waits: list[float] = []

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        import asyncio

        self.waits.append(seconds)
        self.now += max(seconds, 0.0)
        await asyncio.sleep(0)


@pytest.fixture
def search_clock():
    return SearchClock()


@pytest.fixture(autouse=True)
def no_real_topic_searches(monkeypatch, search_clock):
    """Topic searches never reach a real search service: every search answers
    503 unless a test serves a fake one, and no real seconds are waited
    between searches."""
    import httpx

    from app.services import topic_search

    real_client = httpx.AsyncClient

    def unavailable(request):
        return httpx.Response(503, content=b"Unavailable")

    monkeypatch.setattr(
        topic_search,
        "search_client",
        lambda: real_client(transport=httpx.MockTransport(unavailable)),
    )

    # The searches' clock: waiting moves it on at once
    monkeypatch.setattr(topic_search._Pacing, "clock", staticmethod(search_clock))
    monkeypatch.setattr(topic_search._Pacing, "sleep", staticmethod(search_clock.sleep))
    monkeypatch.setattr(topic_search, "_services", {})


@pytest.fixture(autouse=True)
def first_fetch_runs(monkeypatch) -> list[set[int]]:
    """New sources are queued as in the app, but never fetched for real in
    tests: each run records the ids it would have fetched."""
    from app.services.first_fetch import first_fetches

    runs: list[set[int]] = []

    async def record() -> None:
        runs.append(set(first_fetches._waiting))
        first_fetches._waiting.clear()

    monkeypatch.setattr(first_fetches, "run", record)
    yield runs
    first_fetches._waiting.clear()
    first_fetches._running.clear()
