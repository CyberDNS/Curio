"""Putting today's edition together holds up no other request, and the
front page gets its articles with the edition in one request."""

import asyncio
import threading
import time

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.orm import sessionmaker

from app.api.endpoints import articles, newspapers
from app.core.auth import create_access_token
from app.core.database import Base, create_db_engine, database_url, get_db
from app.models.category import Category
from app.models.feed import Feed
from app.models.user import User
from app.services.newspaper_generator import NewspaperGenerator
from tests.test_newspaper_speed import add_articles

# How long the slowed build takes; the other request must not wait for it
BUILD_SECONDS = 1.0


def slowed_build(started: threading.Event):
    real_build = NewspaperGenerator.build_newspaper_for_user

    def build(self, *args, **kwargs):
        started.set()
        time.sleep(BUILD_SECONDS)  # database work, as far as the server can tell
        return real_build(self, *args, **kwargs)

    return build


@pytest.mark.timeout(15)
async def test_other_requests_answer_while_the_edition_is_built(tmp_path, monkeypatch):
    engine = create_db_engine(database_url(tmp_path / "curio.db"))
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, autoflush=False)
    try:
        with sessions() as db:
            user = User(email="reader@example.com", sub="reader", name="Reader")
            db.add(user)
            db.commit()
            user_id = user.id

        app = FastAPI()
        app.include_router(newspapers.router, prefix="/api/newspapers")
        app.include_router(articles.router, prefix="/api/articles")

        def override_get_db():
            db = sessions()
            try:
                yield db
            finally:
                db.close()

        app.dependency_overrides[get_db] = override_get_db
        started = threading.Event()
        monkeypatch.setattr(
            NewspaperGenerator, "build_newspaper_for_user", slowed_build(started)
        )
        headers = {"Authorization": f"Bearer {create_access_token({'sub': user_id})}"}
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            edition = asyncio.create_task(
                client.get(
                    "/api/newspapers/today",
                    params={"fresh": True, "section": "today"},
                    headers=headers,
                )
            )
            await asyncio.to_thread(started.wait, 5)
            begun = time.monotonic()
            counts = await client.get("/api/articles/unread-counts", headers=headers)
            waited = time.monotonic() - begun
            assert counts.status_code == 200
            assert not edition.done()
            assert waited < BUILD_SECONDS / 2
            assert (await edition).status_code == 200
    finally:
        engine.dispose()


@pytest.mark.timeout(15)
async def test_background_build_leaves_the_server_free(
    db_session, test_user, monkeypatch
):
    """The scheduler's builds run in a worker thread too."""
    started = threading.Event()
    monkeypatch.setattr(
        NewspaperGenerator, "build_newspaper_for_user", slowed_build(started)
    )
    ticks = 0

    async def tick():
        nonlocal ticks
        while True:
            await asyncio.sleep(0.05)
            ticks += 1

    ticker = asyncio.create_task(tick())
    try:
        await NewspaperGenerator(db_session).generate_newspapers_for_all_users()
    finally:
        ticker.cancel()
    assert started.is_set()
    # The event loop went on while the build slept
    assert ticks >= 10


def test_fresh_edition_brings_the_articles_of_its_section(
    authenticated_client, db_session, test_user
):
    category = Category(user_id=test_user.id, name="Tech", slug="tech", display_order=1)
    db_session.add(category)
    db_session.commit()

    feed = Feed(user_id=test_user.id, url="https://f.example/rss", title="F")
    db_session.add(feed)
    db_session.commit()
    add_articles(db_session, test_user, category, [feed], 20)

    paper = authenticated_client.get(
        "/api/newspapers/today", params={"fresh": True, "section": "today"}
    ).json()
    listed = authenticated_client.get(
        f"/api/newspapers/{paper['id']}/articles", params={"section": "today"}
    ).json()
    assert paper["articles"] and paper["articles"] == listed

    section = authenticated_client.get(
        "/api/newspapers/today", params={"fresh": True, "section": "tech"}
    ).json()
    assert (
        section["articles"]
        == authenticated_client.get(
            f"/api/newspapers/{section['id']}/articles", params={"section": "tech"}
        ).json()
    )

    # Without a section, the edition comes alone, as before
    plain = authenticated_client.get("/api/newspapers/today").json()
    assert plain["articles"] is None
    assert plain["structure"] == section["structure"]
