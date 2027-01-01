"""The clean-up of old articles holds the write lock only briefly, and a
reader asking for a fresh edition while the database is busy gets the stored
one at once instead of waiting or failing."""

import asyncio
import sqlite3
import threading
import time
from datetime import timedelta

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.api.endpoints import newspapers
from app.core.auth import create_access_token
from app.core.clock import utcnow
from app.core.database import Base, create_db_engine, database_url, get_db
from app.models.article import Article
from app.models.article_open import ArticleOpen
from app.models.category import Category
from app.models.feed import Feed
from app.models.newspaper import Newspaper
from app.models.saved_article import SavedArticle
from app.models.user import User
from app.services import article_cleanup
from app.services.article_cleanup import cleanup_old_articles
from app.services.newspaper_generator import NewspaperGenerator
from tests.test_newspaper_speed import add_articles


def article(db, user, title, *, days_ago, **kwargs):
    created = utcnow() - timedelta(days=days_ago)
    item = Article(
        user_id=user.id,
        title=title,
        link=f"https://example.com/{title.replace(' ', '-')}",
        published_date=created,
        created_at=created,
        **kwargs,
    )
    db.add(item)
    db.commit()
    return item


def test_portions_remove_what_one_pass_removed(db_session, test_user, monkeypatch):
    monkeypatch.setattr(article_cleanup, "PORTION_SIZE", 3)
    monkeypatch.setattr(article_cleanup, "PAUSE_SECONDS", 0)
    old = [article(db_session, test_user, f"Old {i}", days_ago=10) for i in range(7)]
    saved = article(db_session, test_user, "Old saved", days_ago=10)
    db_session.add(SavedArticle(user_id=test_user.id, article_id=saved.id))
    recent = article(
        db_session,
        test_user,
        "Recent",
        days_ago=1,
        is_duplicate=True,
        duplicate_of_id=old[0].id,
        update_of_id=old[5].id,
    )
    kept_member = article(
        db_session,
        test_user,
        "Old member of a saved story",
        days_ago=1,
        is_duplicate=True,
        duplicate_of_id=old[6].id,
    )
    db_session.add(
        ArticleOpen(user_id=test_user.id, article_id=old[4].id, title="Opened")
    )
    db_session.commit()
    old_ids = [a.id for a in old]
    kept = {saved.id, recent.id, kept_member.id}

    result = cleanup_old_articles(db_session)

    db_session.expire_all()
    assert result["deleted_articles"] == 7
    assert sorted(result["article_ids"]) == sorted(old_ids)
    assert {a.id for a in db_session.query(Article)} == kept
    assert db_session.get(Article, recent.id).duplicate_of_id is None
    assert db_session.get(Article, recent.id).update_of_id is None
    assert db_session.get(Article, kept_member.id).duplicate_of_id is None
    opens = db_session.query(ArticleOpen).all()
    assert [o.article_id for o in opens] == [None]
    assert db_session.query(SavedArticle).count() == 1


def test_an_article_saved_meanwhile_stays(db_session, test_user, monkeypatch):
    """Whether an article may go is checked again under the write lock."""
    monkeypatch.setattr(article_cleanup, "PORTION_SIZE", 1)
    monkeypatch.setattr(article_cleanup, "PAUSE_SECONDS", 0)
    first = article(db_session, test_user, "Old first", days_ago=10)
    second = article(db_session, test_user, "Old second", days_ago=10)
    first_id, second_id = first.id, second.id
    real = article_cleanup.ArticleCleanupService._delete_portion

    def save_second_first(self, ids, deletable):
        if ids == [first_id]:
            self.db.add(SavedArticle(user_id=test_user.id, article_id=second_id))
            self.db.commit()
        return real(self, ids, deletable)

    monkeypatch.setattr(
        article_cleanup.ArticleCleanupService, "_delete_portion", save_second_first
    )

    result = cleanup_old_articles(db_session)

    assert result["article_ids"] == [first_id]
    assert db_session.get(Article, second_id) is not None


@pytest.mark.parametrize(
    ("table", "column"),
    [
        ("articles", "duplicate_of_id"),
        ("articles", "update_of_id"),
        ("article_opens", "article_id"),
        ("saved_articles", "article_id"),
    ],
)
def test_rows_pointing_at_an_article_are_found_by_index(db_session, table, column):
    plan = db_session.execute(
        text(f"EXPLAIN QUERY PLAN SELECT 1 FROM {table} WHERE {column} = 1")
    ).all()
    detail = " ".join(row[-1] for row in plan)
    assert "USING" in detail and "INDEX" in detail, detail
    assert f"({column}=?)" in detail, detail


class FileDatabase:
    """The app's newspaper endpoints on a database file, with one reader."""

    def __init__(self, path):
        self.path = path
        self.engine = create_db_engine(database_url(path))
        Base.metadata.create_all(self.engine)
        self.sessions = sessionmaker(bind=self.engine, autoflush=False)
        with self.sessions() as db:
            user = User(email="reader@example.com", sub="reader", name="Reader")
            db.add(user)
            db.commit()
            category = Category(
                user_id=user.id, name="Tech", slug="tech", display_order=1
            )
            db.add(category)
            db.add_all(
                Feed(user_id=user.id, url=f"https://f{i}.example/rss", title=f"F{i}")
                for i in range(3)
            )
            db.commit()
            self.user_id = user.id
        app = FastAPI()
        app.include_router(newspapers.router, prefix="/api/newspapers")

        def override_get_db():
            db = self.sessions()
            try:
                yield db
            finally:
                db.close()

        app.dependency_overrides[get_db] = override_get_db
        self.app = app
        self.headers = {
            "Authorization": f"Bearer {create_access_token({'sub': self.user_id})}"
        }

    def add(self, count, *, days_ago=0, start=0):
        with self.sessions() as db:
            user = db.get(User, self.user_id)
            category = db.query(Category).one()
            feeds = db.query(Feed).all()
            add_articles(
                db, user, category, feeds, count, days_ago=days_ago, start=start
            )

    def build(self):
        with self.sessions() as db:
            NewspaperGenerator(db).build_newspaper_for_user(self.user_id)

    def client(self):
        transport = httpx.ASGITransport(app=self.app, raise_app_exceptions=False)
        return httpx.AsyncClient(transport=transport, base_url="http://test")

    async def fresh_edition(self, client, section="today"):
        begun = time.monotonic()
        response = await client.get(
            "/api/newspapers/today",
            params={"fresh": True, "section": section},
            headers=self.headers,
        )
        return response, time.monotonic() - begun

    def hold_write_lock(self):
        """Another writer: a plain connection holding the write lock."""
        other = sqlite3.connect(
            self.path, isolation_level=None, check_same_thread=False
        )
        other.execute("BEGIN IMMEDIATE")
        return other


@pytest.fixture
def file_db(tmp_path):
    database = FileDatabase(tmp_path / "curio.db")
    yield database
    database.engine.dispose()


@pytest.mark.timeout(20)
async def test_busy_database_gives_the_stored_edition(file_db):
    file_db.add(20)
    file_db.build()
    with file_db.sessions() as db:
        stored = db.query(Newspaper).one()
        stored_id, stored_structure = stored.id, stored.structure
        stored_at = stored.updated_at
    file_db.add(5, start=100)  # new articles a fresh build would take in

    other = file_db.hold_write_lock()
    try:
        async with file_db.client() as client:
            response, waited = await file_db.fresh_edition(client)
    finally:
        other.rollback()
        other.close()

    assert response.status_code == 200, response.text
    assert waited < 5, waited  # not the busy timeout of 30 seconds
    body = response.json()
    assert body["id"] == stored_id
    assert body["structure"] == stored_structure
    assert body["articles"]
    assert {a["id"] for a in body["articles"]} <= set(stored_structure["today"])

    # With the lock free again, the next visit builds the edition afresh
    async with file_db.client() as client:
        response, _ = await file_db.fresh_edition(client)
    assert response.status_code == 200
    with file_db.sessions() as db:
        assert db.query(Newspaper).one().updated_at > stored_at


@pytest.mark.timeout(20)
async def test_without_a_stored_edition_the_build_waits_its_turn(file_db):
    file_db.add(20)
    other = file_db.hold_write_lock()

    def release():
        time.sleep(2)
        other.rollback()
        other.close()

    releaser = threading.Thread(target=release)
    releaser.start()
    try:
        async with file_db.client() as client:
            response, waited = await file_db.fresh_edition(client)
    finally:
        releaser.join()

    assert response.status_code == 200, response.text
    assert waited >= 1.5
    assert response.json()["articles"]


@pytest.mark.timeout(120)
async def test_large_cleanup_is_quick_and_blocks_no_edition(file_db, caplog):
    """10,000 articles, 8,000 of them older than 8 days."""
    file_db.add(8000, days_ago=10)
    file_db.add(2000, start=8000)
    file_db.build()
    with file_db.sessions() as db:
        old_ids = [
            article_id
            for (article_id,) in db.query(Article.id).filter(
                Article.published_date < utcnow() - timedelta(days=8)
            )
        ]
        # Some of today's articles belong to stories and opens of old ones
        recent = db.query(Article).filter(Article.id > max(old_ids)).limit(200).all()
        for i, item in enumerate(recent):
            item.duplicate_of_id = old_ids[i]
            item.update_of_id = old_ids[i + 1]
            db.add(
                ArticleOpen(user_id=file_db.user_id, article_id=old_ids[i], title="x")
            )
        db.commit()

    result = {}

    def clean():
        with file_db.sessions() as db:
            begun = time.monotonic()
            result.update(cleanup_old_articles(db))
            result["seconds"] = time.monotonic() - begun

    cleaner = threading.Thread(target=clean)
    cleaner.start()
    slowest = 0.0
    answers = 0
    async with file_db.client() as client:
        while cleaner.is_alive():
            for section in ("today", "tech"):
                response, waited = await file_db.fresh_edition(client, section)
                assert response.status_code == 200, response.text
                assert response.json()["articles"]
                slowest = max(slowest, waited)
                answers += 1
            await asyncio.sleep(0.05)
    cleaner.join()

    assert result["deleted_articles"] == 8000
    assert result["seconds"] < 60, result
    assert answers >= 1
    # Far from the busy timeout of 30 seconds: an edition alone takes about
    # half a second here, the rest is room for a busy test machine
    assert slowest < 10, slowest
    assert "database is locked" not in caplog.text
    with file_db.sessions() as db:
        assert db.query(Article).count() == 2000
        assert (
            db.query(ArticleOpen).filter(ArticleOpen.article_id.isnot(None)).count()
            == 0
        )
        assert (
            db.query(Article).filter(Article.duplicate_of_id.isnot(None)).count() == 0
        )
        assert db.query(Article).filter(Article.update_of_id.isnot(None)).count() == 0
    print(
        f"clean-up {result['seconds']:.1f}s, {answers} editions, slowest {slowest:.2f}s"
    )
