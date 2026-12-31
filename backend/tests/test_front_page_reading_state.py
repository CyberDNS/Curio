"""Seen, opened and dismissed articles on the front page.

An article that was opened or dismissed leaves the next front page and sits
at the bottom of its section. One that was only seen (on screen for a moment)
keeps its place on a front page of a fixed size until a story not yet seen
needs it, the lowest rated seen one first. Nothing of the day's edition is
lost, and a past day's edition does not change.
"""

import importlib.util
from datetime import date, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text

from app.core.clock import utcnow
from app.models.article import Article
from app.models.category import Category
from app.models.newspaper import Newspaper
from app.services.newspaper_generator import NewspaperGenerator


@pytest.fixture
def tech(db_session, test_user) -> Category:
    category = Category(user_id=test_user.id, name="Tech", slug="tech", display_order=1)
    db_session.add(category)
    db_session.commit()
    return category


def make_article(db_session, user, category, name, score=0.75, **state) -> Article:
    article = Article(
        user_id=user.id,
        category_id=category.id,
        title=name,
        link=f"https://example.com/{name}",
        published_date=utcnow(),
        created_at=utcnow(),
        relevance_score=score,
        summary="Summary",
        is_duplicate=False,
        **state,
    )
    db_session.add(article)
    db_session.commit()
    return article


async def generate(db_session, user, target_date: date | None = None):
    return await NewspaperGenerator(db_session).generate_newspaper_for_user(
        user.id, target_date
    )


class TestGenerator:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("state", ["is_read", "is_dismissed"])
    async def test_opened_or_dismissed_article_leaves_front_page_for_section(
        self, db_session, test_user, tech, state
    ):
        first = make_article(db_session, test_user, tech, "first")
        second = make_article(db_session, test_user, tech, "second")

        paper = await generate(db_session, test_user)
        assert set(paper.structure["today"]) == {first.id, second.id}

        setattr(first, state, True)
        db_session.commit()
        paper = await generate(db_session, test_user)

        assert paper.structure["today"] == [second.id]
        assert paper.structure["categories"]["tech"] == [first.id]

    @pytest.mark.asyncio
    async def test_seen_articles_stay_without_new_ones(
        self, db_session, test_user, tech
    ):
        articles = [
            make_article(db_session, test_user, tech, f"a-{i}", 0.7 + i * 0.02)
            for i in range(4)
        ]
        paper = await generate(db_session, test_user)
        first = list(paper.structure["today"])
        assert len(first) == 4

        for a in articles:
            a.is_shown = True
        db_session.commit()
        paper = await generate(db_session, test_user)

        # Same stories, same number, highest rated first
        assert paper.structure["today"] == [a.id for a in reversed(articles)]
        assert paper.structure["categories"]["tech"] == []

    @pytest.mark.asyncio
    async def test_new_articles_replace_the_lowest_rated_seen_ones(
        self, db_session, test_user, tech
    ):
        # Four places in a 0.7-0.8 category
        seen = [
            make_article(db_session, test_user, tech, f"seen-{i}", 0.7 + i * 0.02)
            for i in range(4)
        ]
        await generate(db_session, test_user)
        for a in seen:
            a.is_shown = True
        db_session.commit()

        new = [
            make_article(db_session, test_user, tech, f"new-{i}", 0.71 + i * 0.02)
            for i in range(2)
        ]
        paper = await generate(db_session, test_user)

        # New ones first, then the best seen ones; the total stays four
        assert paper.structure["today"] == [
            new[1].id,
            new[0].id,
            seen[3].id,
            seen[2].id,
        ]
        assert paper.structure["categories"]["tech"] == [seen[1].id, seen[0].id]

    @pytest.mark.asyncio
    async def test_lead_is_the_best_seen_story_when_all_were_seen(
        self, db_session, test_user, tech
    ):
        low = make_article(db_session, test_user, tech, "low", 0.7)
        high = make_article(db_session, test_user, tech, "high", 0.78)
        await generate(db_session, test_user)
        low.is_shown = True
        high.is_shown = True
        db_session.commit()

        paper = await generate(db_session, test_user)

        assert paper.structure["today"] == [high.id, low.id]

    @pytest.mark.asyncio
    async def test_unseen_story_is_lead_before_a_better_seen_one(
        self, db_session, test_user, tech
    ):
        seen = make_article(db_session, test_user, tech, "seen", 0.78)
        unseen = make_article(db_session, test_user, tech, "unseen", 0.7)
        await generate(db_session, test_user)
        seen.is_shown = True
        db_session.commit()

        paper = await generate(db_session, test_user)

        assert paper.structure["today"] == [unseen.id, seen.id]

    @pytest.mark.asyncio
    async def test_unseen_articles_push_seen_ones_off_and_below_in_section(
        self, db_session, test_user, tech
    ):
        # Four top articles fill the front page of a 0.7-0.8 category
        tops = [
            make_article(db_session, test_user, tech, f"top-{i}", 0.79)
            for i in range(4)
        ]
        waiting = make_article(db_session, test_user, tech, "waiting", 0.7)
        low = make_article(db_session, test_user, tech, "low", 0.65)
        paper = await generate(db_session, test_user)
        assert paper.structure["categories"]["tech"] == [waiting.id, low.id]

        tops[0].is_shown = True
        tops[1].is_read = True
        db_session.commit()
        paper = await generate(db_session, test_user)

        assert set(paper.structure["today"]) == {
            tops[2].id,
            tops[3].id,
            waiting.id,
            low.id,
        }
        # Not yet seen first, then seen, then opened
        assert paper.structure["categories"]["tech"] == [tops[0].id, tops[1].id]
        assert tops[0].is_read is False

    @pytest.mark.asyncio
    async def test_nothing_of_the_edition_is_lost(self, db_session, test_user, tech):
        articles = [
            make_article(db_session, test_user, tech, f"a-{i}", 0.6 + i * 0.05)
            for i in range(8)
        ]
        await generate(db_session, test_user)
        for a in articles[::2]:
            a.is_shown = True
        db_session.commit()

        paper = await generate(db_session, test_user)

        listed = paper.structure["today"] + paper.structure["categories"]["tech"]
        assert sorted(listed) == sorted(a.id for a in articles)

    @pytest.mark.asyncio
    async def test_past_edition_does_not_change(self, db_session, test_user, tech):
        yesterday = date.today() - timedelta(days=1)
        a = make_article(db_session, test_user, tech, "a", 0.8)
        b = make_article(db_session, test_user, tech, "b", 0.75)
        past = await generate(db_session, test_user, yesterday)
        before = past.structure

        a.is_shown = True
        b.is_read = True
        db_session.commit()
        await generate(db_session, test_user)  # today's edition

        stored = (
            db_session.query(Newspaper)
            .filter(Newspaper.user_id == test_user.id, Newspaper.date == yesterday)
            .one()
        )
        assert stored.structure == before
        assert a.newspaper_appearances[yesterday.isoformat()] == "today"

    @pytest.mark.asyncio
    async def test_seen_on_an_earlier_day_fills_places_after_unseen_ones(
        self, db_session, test_user, tech
    ):
        yesterday = date.today() - timedelta(days=1)
        seen = make_article(db_session, test_user, tech, "seen", 0.8)
        unseen = make_article(db_session, test_user, tech, "unseen", 0.75)
        await generate(db_session, test_user, yesterday)
        seen.is_shown = True
        db_session.commit()

        paper = await generate(db_session, test_user)

        assert paper.structure["today"] == [unseen.id, seen.id]

    @pytest.mark.asyncio
    async def test_seen_on_an_earlier_day_without_a_place_stays_away(
        self, db_session, test_user, tech
    ):
        yesterday = date.today() - timedelta(days=1)
        seen = make_article(db_session, test_user, tech, "seen", 0.78)
        await generate(db_session, test_user, yesterday)
        seen.is_shown = True
        db_session.commit()
        unseen = [
            make_article(db_session, test_user, tech, f"unseen-{i}", 0.72)
            for i in range(4)
        ]

        paper = await generate(db_session, test_user)

        assert set(paper.structure["today"]) == {a.id for a in unseen}
        assert seen.id not in paper.structure["categories"].get("tech", [])

    @pytest.mark.asyncio
    async def test_opened_on_an_earlier_day_does_not_come_back(
        self, db_session, test_user, tech
    ):
        yesterday = date.today() - timedelta(days=1)
        opened = make_article(db_session, test_user, tech, "opened", 0.8)
        unseen = make_article(db_session, test_user, tech, "unseen", 0.75)
        await generate(db_session, test_user, yesterday)
        opened.is_read = True
        db_session.commit()

        paper = await generate(db_session, test_user)

        assert paper.structure["today"] == [unseen.id]
        assert opened.id not in paper.structure["categories"].get("tech", [])

    @pytest.mark.asyncio
    async def test_section_lists_opened_and_dismissed_after_open_ones(
        self, db_session, test_user, tech
    ):
        # Four top articles fill the front page of a 0.7-0.8 category
        for i in range(4):
            make_article(db_session, test_user, tech, f"top-{i}", 0.79)
        opened = make_article(db_session, test_user, tech, "opened", 0.78, is_read=True)
        rest = make_article(db_session, test_user, tech, "rest", 0.7)

        paper = await generate(db_session, test_user)

        assert paper.structure["categories"]["tech"] == [rest.id, opened.id]

    @pytest.mark.asyncio
    async def test_opened_article_makes_room_for_the_next_one(
        self, db_session, test_user, tech
    ):
        tops = [
            make_article(db_session, test_user, tech, f"top-{i}", 0.79)
            for i in range(4)
        ]
        waiting = make_article(db_session, test_user, tech, "waiting", 0.7)
        paper = await generate(db_session, test_user)
        assert waiting.id not in paper.structure["today"]

        tops[0].is_read = True
        db_session.commit()
        paper = await generate(db_session, test_user)

        assert waiting.id in paper.structure["today"]
        assert tops[0].id in paper.structure["categories"]["tech"]


class TestApi:
    def test_opening_marks_read_and_seen(
        self, authenticated_client, db_session, test_user, tech
    ):
        a = make_article(db_session, test_user, tech, "a")
        b = make_article(db_session, test_user, tech, "b")

        authenticated_client.post(f"/api/articles/{a.id}/open")
        authenticated_client.put(f"/api/articles/{b.id}", json={"is_read": True})

        for article in (a, b):
            db_session.refresh(article)
            assert article.is_read is True
            assert article.is_shown is True

    def test_menu_counts_count_articles_not_yet_seen(
        self, authenticated_client, db_session, test_user, tech
    ):
        articles = [
            make_article(db_session, test_user, tech, f"a-{i}") for i in range(3)
        ]
        authenticated_client.get("/api/newspapers/today")

        authenticated_client.post(
            "/api/articles/mark-shown", json={"article_ids": [articles[0].id]}
        )
        counts = authenticated_client.get("/api/articles/unread-counts").json()

        assert counts["today"] == 2

    def test_mark_shown_keeps_articles_unread(
        self, authenticated_client, db_session, test_user, tech
    ):
        a = make_article(db_session, test_user, tech, "a")
        b = make_article(db_session, test_user, tech, "b")

        response = authenticated_client.post(
            "/api/articles/mark-shown", json={"article_ids": [a.id, b.id]}
        )

        assert response.status_code == 200
        assert response.json() == {"updated": 2}
        db_session.refresh(a)
        assert a.is_shown is True
        assert a.is_read is False

    def test_mark_shown_ignores_articles_of_other_users(
        self, authenticated_client, db_session, test_user, tech
    ):
        from app.models.user import User

        other = User(
            email="other@example.com", sub="other_123", name="Other", is_active=True
        )
        db_session.add(other)
        db_session.commit()
        foreign = make_article(db_session, other, tech, "foreign")

        response = authenticated_client.post(
            "/api/articles/mark-shown", json={"article_ids": [foreign.id]}
        )

        assert response.json() == {"updated": 0}
        db_session.refresh(foreign)
        assert foreign.is_shown is False

    def test_dismiss_is_no_vote_and_can_be_undone(
        self, authenticated_client, db_session, test_user, tech
    ):
        a = make_article(db_session, test_user, tech, "a", 0.8)

        response = authenticated_client.put(
            f"/api/articles/{a.id}", json={"is_dismissed": True}
        )

        assert response.status_code == 200
        body = response.json()
        assert body["is_dismissed"] is True
        assert body["user_vote"] == 0
        assert body["relevance_score"] == 0.8
        assert body["adjusted_relevance_score"] is None
        assert body["is_read"] is False

        response = authenticated_client.put(
            f"/api/articles/{a.id}", json={"is_dismissed": False}
        )
        assert response.json()["is_dismissed"] is False

    def test_dismiss_teaches_no_subject(
        self, authenticated_client, db_session, test_user, tech, mocker
    ):
        rebuild = mocker.patch(
            "app.services.downvote_handler.DownvoteHandler.rebuild_prototypes"
        )
        a = make_article(db_session, test_user, tech, "a")

        authenticated_client.put(f"/api/articles/{a.id}", json={"is_dismissed": True})

        rebuild.assert_not_called()

    def test_fresh_edition_reflects_changes_at_once(
        self, authenticated_client, db_session, test_user, tech
    ):
        a = make_article(db_session, test_user, tech, "a")
        b = make_article(db_session, test_user, tech, "b")
        paper = authenticated_client.get("/api/newspapers/today").json()
        assert set(paper["structure"]["today"]) == {a.id, b.id}

        authenticated_client.put(f"/api/articles/{a.id}", json={"is_dismissed": True})
        authenticated_client.put(f"/api/articles/{b.id}", json={"is_read": True})
        c = make_article(db_session, test_user, tech, "c")

        stored = authenticated_client.get("/api/newspapers/today").json()
        assert set(stored["structure"]["today"]) == {a.id, b.id}

        fresh = authenticated_client.get(
            "/api/newspapers/today", params={"fresh": "true"}
        ).json()
        assert fresh["id"] == paper["id"]
        assert fresh["structure"]["today"] == [c.id]
        assert set(fresh["structure"]["categories"]["tech"]) == {a.id, b.id}

        section = authenticated_client.get(
            f"/api/newspapers/{fresh['id']}/articles", params={"section": "tech"}
        ).json()
        assert {s["id"] for s in section} == {a.id, b.id}


def load_migration():
    path = next(
        Path(__file__).parent.parent.glob(
            "alembic/versions/*_add_dismissed_and_shown_to_articles.py"
        )
    )
    spec = importlib.util.spec_from_file_location("dismissed_and_shown", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_migration_turns_recent_read_flags_into_shown(tmp_path):
    """Recent read flags were mostly set by scrolling; older ones stay read."""
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    engine = create_engine(f"sqlite:///{tmp_path / 'curio.db'}")
    now = utcnow()
    with engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE articles (id INTEGER PRIMARY KEY, "
                "is_read BOOLEAN, created_at DATETIME)"
            )
        )
        rows = [
            (1, True, now - timedelta(hours=2)),  # recent, read by scrolling
            (2, False, now - timedelta(hours=2)),  # recent, unread
            (3, True, now - timedelta(days=3)),  # older, keeps its read flag
        ]
        for row in rows:
            conn.execute(
                text("INSERT INTO articles VALUES (:id, :read, :created)"),
                {"id": row[0], "read": row[1], "created": row[2]},
            )

        migration = load_migration()
        with Operations.context(MigrationContext.configure(conn)):
            migration.upgrade()

        result = conn.execute(
            text("SELECT id, is_read, is_shown, is_dismissed FROM articles ORDER BY id")
        ).all()

    assert [tuple(r) for r in result] == [
        (1, 0, 1, 0),
        (2, 0, 0, 0),
        (3, 1, 0, 0),
    ]
    engine.dispose()


def load_seen_migration():
    path = next(
        Path(__file__).parent.parent.glob(
            "alembic/versions/*_read_articles_are_seen.py"
        )
    )
    spec = importlib.util.spec_from_file_location("read_articles_are_seen", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_migration_marks_read_articles_seen(tmp_path):
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    engine = create_engine(f"sqlite:///{tmp_path / 'curio.db'}")
    with engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE articles (id INTEGER PRIMARY KEY, "
                "is_read BOOLEAN, is_shown BOOLEAN, is_dismissed BOOLEAN)"
            )
        )
        conn.execute(
            text(
                "INSERT INTO articles VALUES "
                "(1, 1, 0, 0), (2, 0, 0, 0), (3, 0, 1, 0), (4, 0, 0, 1)"
            )
        )

        with Operations.context(MigrationContext.configure(conn)):
            load_seen_migration().upgrade()

        result = conn.execute(
            text("SELECT id, is_read, is_shown, is_dismissed FROM articles ORDER BY id")
        ).all()

    assert [tuple(r) for r in result] == [
        (1, 1, 1, 0),
        (2, 0, 0, 0),
        (3, 0, 1, 0),
        (4, 0, 0, 1),
    ]
    engine.dispose()
