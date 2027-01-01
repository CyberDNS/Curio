"""Putting an edition together stays cheap however many articles are kept,
and the newspaper pages get only what their cards show."""

import json
from datetime import timedelta

import pytest
from sqlalchemy import event

from app.core.clock import utcnow
from app.models.article import Article
from app.models.category import Category
from app.models.feed import Feed
from app.models.saved_article import SavedArticle
from app.services.newspaper_generator import NewspaperGenerator

EMBEDDING = json.dumps([0.1] * 64)


@pytest.fixture
def section(db_session, test_user):
    category = Category(user_id=test_user.id, name="Tech", slug="tech", display_order=1)
    db_session.add(category)
    db_session.commit()
    return category


@pytest.fixture
def feeds(db_session, test_user):
    feeds = [
        Feed(user_id=test_user.id, url=f"https://f{i}.example/rss", title=f"F{i}")
        for i in range(2)
    ]
    db_session.add_all(feeds)
    db_session.commit()
    return feeds


def add_articles(db, user, category, feeds, count, *, days_ago=0, start=0):
    """Articles of today, or kept ones that were in earlier editions."""
    now = utcnow()
    articles = []
    for i in range(start, start + count):
        created = now - timedelta(days=days_ago, minutes=i % 600)
        appearances = {}
        if days_ago:
            for d in range(1, 4):
                appearances[(created + timedelta(days=d - 1)).date().isoformat()] = (
                    "today" if d == 1 else "tech"
                )
        articles.append(
            Article(
                user_id=user.id,
                feed_id=feeds[i % len(feeds)].id,
                category_id=category.id,
                title=f"Article {i}",
                link=f"https://example.com/{i}",
                content="Full text " * 50,
                summary=f"Summary {i}",
                relevance_score=0.6 + (i % 40) / 100,
                title_embedding=EMBEDDING,
                newspaper_appearances=appearances or None,
                is_shown=bool(days_ago),
                seen_at=created if days_ago else None,
                created_at=created,
                published_date=created,
            )
        )
    db.add_all(articles)
    db.commit()
    return articles


async def count_rebuild_queries(db, user_id):
    """How many statements putting the edition together again runs."""
    statements = []

    def listener(conn, cursor, statement, *args):
        statements.append(statement)

    db.expire_all()
    engine = db.get_bind()
    event.listen(engine, "before_cursor_execute", listener)
    try:
        await NewspaperGenerator(db).generate_newspaper_for_user(user_id)
    finally:
        event.remove(engine, "before_cursor_execute", listener)
    return len(statements)


@pytest.mark.asyncio
async def test_edition_queries_do_not_grow_with_kept_articles(
    db_session, test_user, section, feeds
):
    add_articles(db_session, test_user, section, feeds, 30)
    add_articles(db_session, test_user, section, feeds, 10, days_ago=5, start=1000)
    await NewspaperGenerator(db_session).generate_newspaper_for_user(test_user.id)
    few = await count_rebuild_queries(db_session, test_user.id)

    # Many more kept articles, from many earlier editions
    for day in range(6, 16):
        add_articles(
            db_session, test_user, section, feeds, 40, days_ago=day, start=day * 1000
        )
    many = await count_rebuild_queries(db_session, test_user.id)

    assert many == few
    assert few <= 30  # a handful, whatever is kept


def test_newspaper_list_is_lean_and_carries_saved_state(
    authenticated_client, db_session, test_user, section, feeds
):
    articles = add_articles(db_session, test_user, section, feeds, 5)
    saved = SavedArticle(user_id=test_user.id, article_id=articles[0].id)
    db_session.add(saved)
    db_session.commit()

    paper = authenticated_client.get(
        "/api/newspapers/today", params={"fresh": True}
    ).json()
    listed = []
    for part in ("today", "tech"):
        response = authenticated_client.get(
            f"/api/newspapers/{paper['id']}/articles", params={"section": part}
        )
        assert response.status_code == 200
        listed += response.json()
    assert {a["id"] for a in listed} == {a.id for a in articles}
    for item in listed:
        assert "title_embedding" not in item
        assert "content" not in item
        assert "newspaper_appearances" not in item
        assert item["is_saved"] == (item["id"] == articles[0].id)
        assert item["saved_article_id"] == (
            saved.id if item["id"] == articles[0].id else None
        )

    # The full article keeps its embedding, e.g. for the compare view
    full = authenticated_client.get(f"/api/articles/{articles[0].id}").json()
    assert full["title_embedding"] == EMBEDDING
