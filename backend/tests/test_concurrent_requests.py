"""Concurrent authenticated requests must not deadlock the database pool.

A page load fires many API requests at once (e.g. one saved-article check per
visible article card). With the old 15-connection pool, the first request past
15 blocked the event loop while waiting for a connection, so the requests
holding the connections could never finish and release theirs; the page then
hung until QueuePool's timeout expired.
"""

import asyncio

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.orm import sessionmaker

from app.api.endpoints import articles
from app.core.auth import create_access_token
from app.core.database import Base, create_db_engine, database_url, get_db
from app.models.user import User

BURST = 55


@pytest.mark.timeout(15)
async def test_page_load_burst_succeeds(tmp_path):
    """More concurrent authenticated requests than the old pool allowed all succeed."""
    # A one-second pool timeout makes a regression fail quickly instead of 30s.
    engine = create_db_engine(database_url(tmp_path / "curio.db"), pool_timeout=1)
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, autoflush=False)
    try:
        with sessions() as db:
            user = User(email="burst@example.com", sub="burst", name="Burst")
            db.add(user)
            db.commit()
            user_id = user.id

        app = FastAPI()
        app.include_router(articles.router, prefix="/api/articles")

        def override_get_db():
            db = sessions()
            try:
                yield db
            finally:
                db.close()

        app.dependency_overrides[get_db] = override_get_db
        headers = {"Authorization": f"Bearer {create_access_token({'sub': user_id})}"}
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            responses = await asyncio.gather(
                *(
                    client.get("/api/articles/unread-counts", headers=headers)
                    for _ in range(BURST)
                )
            )
        assert [response.status_code for response in responses] == [200] * BURST
        assert all(response.json() == {"today": 0} for response in responses)
    finally:
        engine.dispose()
