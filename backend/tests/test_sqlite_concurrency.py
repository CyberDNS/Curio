"""Several writers on the database file: SQLite allows one at a time.

Feeds are fetched and articles rated in parallel while several readers read,
vote, save and dismiss. Nothing may fail with "database is locked", and no
write transaction may stay open while Curio waits for the AI or a website.
"""

import asyncio
import json
import logging
import random
import threading
import time
from unittest.mock import Mock, patch

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import event, text
from sqlalchemy.orm import sessionmaker

from app.api.endpoints import articles, newspapers, saved_articles, status
from app.core.auth import create_access_token
from app.core.clock import utcnow
from app.core.config import settings
from app.core.database import Base, create_db_engine, database_url, get_db
from app.models.article import Article
from app.models.category import Category
from app.models.feed import Feed
from app.models.settings import UserSettings
from app.models.user import User
from app.services import llm_processor
from app.services.llm_processor import LLMProcessor
from app.services.newspaper_generator import NewspaperGenerator
from app.services.rate_limiter import TokenBucketRateLimiter
from app.services.rss_fetcher import RSSFetcher
from tests.test_stories import bag_of_words

READERS = ("alice", "bob", "carol")
FEEDS_PER_READER = 2
ITEMS_PER_FEED = 6
# How long the stand-ins for the AI and the websites take to answer
AI_SECONDS = 0.05
WEB_SECONDS = 0.05
# Two tabs of every reader
READER_THREADS = 2
SUBJECTS = ("battery plant opens", "council budget vote", "election storage")


class WriteLocks:
    """Who holds the write lock of the database file, and for how long."""

    def __init__(self, engine):
        self.holders: dict[int, tuple[int, float]] = {}
        self.longest = 0.0
        self.total = 0.0
        self.count = 0
        self.lock = threading.Lock()

        @event.listens_for(engine, "before_cursor_execute")
        def started(connection, cursor, statement, parameters, context, many):
            dbapi = connection.connection.dbapi_connection
            if dbapi.in_transaction:
                with self.lock:
                    self.holders.setdefault(
                        id(dbapi), (threading.get_ident(), time.monotonic())
                    )

        def ended(dbapi):
            with self.lock:
                held = self.holders.pop(id(dbapi), None)
                if held:
                    duration = time.monotonic() - held[1]
                    self.longest = max(self.longest, duration)
                    self.total += duration
                    self.count += 1

        @event.listens_for(engine, "commit")
        def committed(connection):
            ended(connection.connection.dbapi_connection)

        @event.listens_for(engine, "rollback")
        def rolled_back(connection):
            ended(connection.connection.dbapi_connection)

        @event.listens_for(engine.pool, "checkin")
        def returned(dbapi, record):
            ended(dbapi)

    def held_by_this_thread(self) -> bool:
        me = threading.get_ident()
        with self.lock:
            return any(thread == me for thread, _ in self.holders.values())


@pytest.fixture
def file_engine(tmp_path):
    engine = create_db_engine(database_url(tmp_path / "curio.db"))
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


@pytest.fixture(autouse=True)
def quiet_world(tmp_path, monkeypatch, fake_dns):
    monkeypatch.setattr(settings, "MEDIA_ROOT", str(tmp_path / "media"))
    monkeypatch.setattr(settings, "LLM_MAX_CONCURRENT", 5)
    monkeypatch.setattr(settings, "FEED_FETCH_CONCURRENCY", 5)
    monkeypatch.setattr(
        llm_processor, "_shared_rate_limiter", TokenBucketRateLimiter(10_000_000)
    )
    for name in READERS:
        fake_dns[f"{name}.example"] = ["93.184.216.34"]


def seed(session_factory) -> dict[str, int]:
    """Readers with categories, feeds and rated, seen articles of a few subjects."""
    ids = {}
    with session_factory() as db:
        for name in READERS:
            user = User(email=f"{name}@example.com", sub=f"sub-{name}", name=name)
            db.add(user)
            db.flush()
            ids[name] = user.id
            db.add(
                UserSettings(
                    user_id=user.id, key="llm_selection_prompt", value="Batteries"
                )
            )
            category = Category(
                user_id=user.id, name="Tech", slug=f"{name}-tech", description="Tech"
            )
            db.add(category)
            db.flush()
            for f in range(FEEDS_PER_READER):
                feed = Feed(
                    user_id=user.id,
                    url=f"https://{name}.example/feed{f}.xml",
                    title=f"{name} {f}",
                    is_active=True,
                    load_full_text=False,
                )
                db.add(feed)
                db.flush()
                for i in range(10):
                    subject = SUBJECTS[i % len(SUBJECTS)]
                    db.add(
                        Article(
                            user_id=user.id,
                            feed_id=feed.id,
                            category_id=category.id,
                            title=f"Earlier {subject} {f}-{i}",
                            link=f"https://{name}.example/earlier/{f}/{i}",
                            summary="Seen before",
                            llm_title=f"Earlier {subject}",
                            relevance_score=0.8,
                            subject_en=subject,
                            title_embedding=json.dumps(bag_of_words(subject)),
                            is_shown=True,
                            published_date=utcnow(),
                        )
                    )
        db.commit()
    return ids


def feed_xml(name: str, feed: int) -> str:
    items = "".join(
        f"<item><title>{SUBJECTS[i % len(SUBJECTS)]} news {feed}-{i}</title>"
        f"<link>https://{name}.example/new/{feed}/{i}</link>"
        f"<description>About {SUBJECTS[i % len(SUBJECTS)]}</description></item>"
        for i in range(ITEMS_PER_FEED)
    )
    return (
        '<?xml version="1.0"?><rss version="2.0"><channel><title>News</title>'
        f"<link>https://{name}.example</link>{items}</channel></rss>"
    )


def reader_app(session_factory) -> FastAPI:
    app = FastAPI()
    app.include_router(articles.router, prefix="/api/articles")
    app.include_router(newspapers.router, prefix="/api/newspapers")
    app.include_router(saved_articles.router, prefix="/api/saved-articles")
    app.include_router(status.router, prefix="/api/status")

    def session():
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = session
    return app


def read_and_change(app, user_id: int, stop: threading.Event, problems: list):
    """One reader: looks at the newspaper and changes their articles."""
    headers = {"Authorization": f"Bearer {create_access_token({'sub': user_id})}"}
    rng = random.Random(user_id)
    requests = 0

    with TestClient(app) as client:

        def call(method: str, url: str, **kwargs):
            try:
                response = client.request(method, url, headers=headers, **kwargs)
            except Exception as error:
                problems.append(f"{method} {url}: {error!r}")
                return None
            if response.status_code >= 500:
                problems.append(f"{method} {url}: {response.status_code}")
            return response

        while not stop.is_set() or requests < 5:
            requests += 1
            listed = call("GET", "/api/articles/")
            call("GET", "/api/newspapers/today")
            call("GET", "/api/status")
            items = listed.json() if listed and listed.status_code == 200 else []
            if not items:
                continue
            article = rng.choice(items)["id"]
            call("PUT", f"/api/articles/{article}", json={"is_read": True})
            call(
                "POST",
                "/api/articles/mark-shown",
                json={"article_ids": [i["id"] for i in items[:5]]},
            )
            # A second save of the same article is refused, not an error
            call(
                "POST",
                "/api/saved-articles/",
                json={"article_id": article, "tag_names": ["later"]},
            )
            dismissed = rng.choice(items)["id"]
            call("PUT", f"/api/articles/{dismissed}", json={"is_dismissed": True})
            call("POST", f"/api/articles/{article}/open")


@pytest.mark.timeout(300)
async def test_rating_and_fetching_while_readers_read_and_change(file_engine, caplog):
    session_factory = sessionmaker(bind=file_engine, autoflush=False)
    user_ids = seed(session_factory)
    locks = WriteLocks(file_engine)
    waits_with_lock: list[str] = []

    def check_no_lock(what: str):
        if locks.held_by_this_thread():
            waits_with_lock.append(what)

    async def ai(**kwargs):
        check_no_lock("AI")
        await asyncio.sleep(AI_SECONDS * random.random() * 2)
        prompt = kwargs["messages"][1]["content"]
        title = next(
            (line[7:] for line in prompt.splitlines() if line.startswith("Title: ")),
            "Story",
        )
        return Mock(
            choices=[
                Mock(
                    message=Mock(
                        content=json.dumps(
                            {
                                "title": title,
                                "summary": "Summary",
                                "relevance_score": 0.7,
                                "language": "en",
                                "subject_en": title.split(" news")[0],
                                "update": True,
                            }
                        )
                    )
                )
            ],
            usage=None,
        )

    async def embed(model, input):
        check_no_lock("embedding")
        await asyncio.sleep(AI_SECONDS)
        return Mock(data=[Mock(embedding=bag_of_words(input))], usage=None)

    async def web(request: httpx.Request) -> httpx.Response:
        check_no_lock(f"website {request.url}")
        await asyncio.sleep(WEB_SECONDS * random.random() * 2)
        host, path = request.url.host, request.url.path
        if path.startswith("/feed"):
            return httpx.Response(200, text=feed_xml(host.split(".")[0], int(path[5])))
        return httpx.Response(404)

    real_client = httpx.AsyncClient

    def client_factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(web)
        return real_client(*args, **kwargs)

    app = reader_app(session_factory)
    stop = threading.Event()
    problems: list[str] = []
    readers = [
        threading.Thread(
            target=read_and_change, args=(app, user_id, stop, problems), daemon=True
        )
        for user_id in user_ids.values()
        for _ in range(READER_THREADS)
    ]
    for reader in readers:
        reader.start()

    async def fetch():
        with session_factory() as db:
            count = await RSSFetcher(db).fetch_all_feeds(days_back=7)
        return count

    async def rate():
        with session_factory() as db:
            processor = LLMProcessor(db)
            with (
                patch.object(processor.client.chat.completions, "create", ai),
                patch.object(
                    processor.duplicate_detector.client.embeddings, "create", embed
                ),
                patch.object(processor.duplicate_detector, "embedding_model", "m"),
            ):
                rated = 0
                for _ in range(20):
                    rated += await processor.process_articles()
                    with session_factory() as check:
                        waiting = (
                            check.query(Article)
                            .filter(Article.summary.is_(None))
                            .count()
                        )
                    if not waiting and fetched.done():
                        break
                    await asyncio.sleep(0.05)
                return rated

    async def newspapers_now():
        with session_factory() as db:
            await asyncio.sleep(0.2)
            return await NewspaperGenerator(db).generate_newspapers_for_all_users()

    with (
        caplog.at_level(logging.WARNING),
        patch("httpx.AsyncClient", side_effect=client_factory),
    ):
        fetched = asyncio.ensure_future(fetch())
        rated, newspaper_results, new_articles = await asyncio.gather(
            rate(), newspapers_now(), fetched
        )
        stop.set()
        await asyncio.to_thread(lambda: [r.join(timeout=60) for r in readers])

    expected_new = len(READERS) * FEEDS_PER_READER * ITEMS_PER_FEED
    assert new_articles == expected_new
    assert rated == expected_new
    assert newspaper_results["failed"] == 0
    assert problems == []
    assert "locked" not in caplog.text
    assert waits_with_lock == []
    with file_engine.connect() as connection:
        assert (
            connection.execute(
                text("SELECT count(*) FROM articles WHERE summary IS NULL")
            ).scalar()
            == 0
        )
        assert connection.exec_driver_sql("PRAGMA foreign_key_check").all() == []
    # Every write transaction was short
    assert locks.longest < 5
