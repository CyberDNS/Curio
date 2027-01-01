"""Putting an edition together stays cheap however many articles are kept,
and the newspaper pages get only what their cards show."""

import json
from datetime import timedelta
from unittest.mock import patch

import pytest
from sqlalchemy import event

from app.core.clock import utcnow
from app.models.article import Article
from app.models.category import Category
from app.models.feed import Feed
from app.models.saved_article import SavedArticle
from app.services.downvote_handler import DownvoteHandler
from app.services.duplicate_detector import repick_leads_for_user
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


class Statements:
    """The statements run on the engine while in the block, with parameters."""

    def __init__(self, db):
        self.engine = db.get_bind()
        self.seen: list[tuple[str, tuple]] = []

    def _listener(self, conn, cursor, statement, parameters, *args):
        self.seen.append((statement, tuple(parameters or ())))

    def __enter__(self):
        event.listen(self.engine, "before_cursor_execute", self._listener)
        return self

    def __exit__(self, *exc):
        event.remove(self.engine, "before_cursor_execute", self._listener)


def reads_every_article(db, statement, parameters) -> list[str]:
    """The steps of a statement's query plan that go through all articles, or
    all of one reader's: a scan of the table or of an index, or a search by
    the reader alone. A row of an article is large (its texts), so such a
    step reads a large part of the database file."""
    plan = db.connection().exec_driver_sql(
        "EXPLAIN QUERY PLAN " + statement, parameters
    )
    steps = [row[3] for row in plan]
    return [
        step
        for step in steps
        if step.startswith("SCAN articles")
        or (step.startswith("SEARCH articles") and step.endswith("(user_id=?)"))
    ]


@pytest.mark.asyncio
async def test_edition_and_pages_read_no_statement_over_all_articles(
    authenticated_client, db_session, test_user, section, feeds
):
    today = add_articles(db_session, test_user, section, feeds, 20)
    kept = add_articles(
        db_session, test_user, section, feeds, 20, days_ago=5, start=100
    )
    # Something of everything a build looks at: stories, opened and
    # down-voted articles, loosely related ones
    for member in today[1:4]:
        member.is_duplicate = True
        member.duplicate_of_id = today[0].id
    today[5].relevance_score = 0.5
    today[6].relevance_score = 0.45
    for a in kept[:4]:
        a.is_read = True
        a.opened_at = a.created_at
    kept[5].user_vote = -1
    kept[5].vote_updated_at = kept[5].created_at
    db_session.commit()

    with (
        patch(
            "app.services.downvote_handler.create_chat_client",
            side_effect=AssertionError("no AI call"),
        ),
        Statements(db_session) as statements,
    ):
        paper = authenticated_client.get(
            "/api/newspapers/today", params={"fresh": True}
        ).json()
        for part in ("today", "tech"):
            authenticated_client.get(
                f"/api/newspapers/{paper['id']}/articles", params={"section": part}
            )
        authenticated_client.get("/api/articles/unread-counts")

    on_articles = [
        (statement, parameters)
        for statement, parameters in statements.seen
        if statement.lstrip().upper().startswith("SELECT") and " articles" in statement
    ]
    assert on_articles
    walks = {
        " ".join(statement.split())[:300]: steps
        for statement, parameters in on_articles
        if (steps := reads_every_article(db_session, statement, parameters))
    }
    assert walks == {}


@pytest.mark.asyncio
async def test_source_preferences_are_worked_out_once_per_build(
    db_session, test_user, section, feeds
):
    today = add_articles(db_session, test_user, section, feeds, 6)
    for member in today[1:3]:
        member.is_duplicate = True
        member.duplicate_of_id = today[0].id
    db_session.commit()

    with Statements(db_session) as statements:
        await NewspaperGenerator(db_session).generate_newspaper_for_user(test_user.id)

    preference_statements = [
        s for s, _ in statements.seen if "source_preference_resets" in s
    ]
    assert len(preference_statements) == 1


@pytest.mark.asyncio
async def test_a_second_build_leaves_recorded_articles_unchanged(
    db_session, test_user, section, feeds
):
    add_articles(db_session, test_user, section, feeds, 5)
    await NewspaperGenerator(db_session).generate_newspaper_for_user(test_user.id)
    db_session.expire_all()
    before = {a.id: a.updated_at for a in db_session.query(Article).all()}

    with Statements(db_session) as statements:
        await NewspaperGenerator(db_session).generate_newspaper_for_user(test_user.id)

    db_session.expire_all()
    after = {a.id: a.updated_at for a in db_session.query(Article).all()}
    assert after == before
    assert not [s for s, _ in statements.seen if s.startswith("UPDATE articles")]


def test_downvote_prototypes_are_reused_until_the_downvotes_change(
    db_session, test_user, section, feeds
):
    articles = add_articles(db_session, test_user, section, feeds, 3)
    articles[0].user_vote = -1
    db_session.commit()

    with patch.object(
        DownvoteHandler,
        "_compute_prototypes",
        autospec=True,
        side_effect=DownvoteHandler._compute_prototypes,
    ) as compute:
        first = DownvoteHandler(db_session, test_user.id).get_prototypes()
        again = DownvoteHandler(db_session, test_user.id).get_prototypes()
        assert compute.call_count == 1
        assert [list(p) for p in again] == [list(p) for p in first]

        # Another down-vote: computed again, with it
        articles[1].user_vote = -1
        db_session.commit()
        assert len(DownvoteHandler(db_session, test_user.id).get_prototypes()) == 2
        assert compute.call_count == 2

        # Asked to rebuild: computed again whatever is kept
        DownvoteHandler(db_session, test_user.id).rebuild_prototypes()
        assert compute.call_count == 3


def test_newspaper_pages_never_read_the_large_texts(
    authenticated_client, db_session, test_user, section, feeds
):
    add_articles(db_session, test_user, section, feeds, 6)
    paper = authenticated_client.get(
        "/api/newspapers/today", params={"fresh": True}
    ).json()

    with Statements(db_session) as statements:
        for part in ("today", "tech"):
            response = authenticated_client.get(
                f"/api/newspapers/{paper['id']}/articles", params={"section": part}
            )
            assert response.status_code == 200
        authenticated_client.get("/api/articles/unread-counts")

    assert statements.seen
    for statement, _ in statements.seen:
        assert "articles.title_embedding" not in statement
        assert "articles.content" not in statement
        assert "articles.full_text" not in statement


def test_leads_are_picked_again_only_in_groups_not_in_a_newspaper(
    db_session, test_user, section, feeds
):
    # A group that was in an edition, and one of today that was not; in both
    # the member would be the better lead
    shown = add_articles(db_session, test_user, section, feeds, 2, days_ago=2)
    fresh = add_articles(db_session, test_user, section, feeds, 2, start=10)
    for lead, member in (shown, fresh):
        lead.relevance_score = 0.5
        member.relevance_score = 0.9
        member.is_duplicate = True
        member.duplicate_of_id = lead.id
    db_session.commit()
    shown_ids = {a.id for a in shown}
    fresh_ids = [a.id for a in fresh]
    user_id = test_user.id
    db_session.expunge_all()
    loaded = set()

    def on_load(article, context):
        loaded.add(article.id)

    event.listen(Article, "load", on_load)
    try:
        assert repick_leads_for_user(db_session, user_id) == 1
    finally:
        event.remove(Article, "load", on_load)

    # Only the articles of the group not yet in a newspaper were loaded ...
    assert loaded == set(fresh_ids)
    db_session.expire_all()
    # ... it got the better lead, the other group keeps its lead
    lead, member = (db_session.get(Article, i) for i in fresh_ids)
    assert not member.is_duplicate and lead.duplicate_of_id == member.id
    shown_lead, shown_member = sorted(shown_ids)
    assert db_session.get(Article, shown_member).duplicate_of_id == shown_lead
