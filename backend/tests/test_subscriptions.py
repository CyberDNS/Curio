"""Sources a reader subscribes to: paywall marks, ranking and the hint."""

from datetime import timedelta

import pytest

from app.core.auth import create_access_token
from app.core.clock import utcnow
from app.models.article import Article
from app.models.category import Category
from app.models.feed import Feed
from app.models.user import User
from app.services.duplicate_detector import (
    DuplicateDetector,
    lead_key,
    repick_leads_for_user,
)
from app.services.newspaper_generator import NewspaperGenerator
from app.services.subscriptions import worth_subscribing

PAID_URL = "https://paid.example/feed.xml"


def headers_for(user: User) -> dict:
    return {"Authorization": f"Bearer {create_access_token(data={'sub': user.id})}"}


def make_user(db, n: int) -> User:
    user = User(email=f"reader{n}@example.com", sub=f"reader-{n}", name=f"Reader {n}")
    db.add(user)
    db.commit()
    return user


def make_feed(db, user, url=PAID_URL, source="Paid Daily", subscribed=False) -> Feed:
    feed = Feed(
        user_id=user.id,
        url=url,
        title=source,
        source_title=source,
        is_subscribed=subscribed,
    )
    db.add(feed)
    db.commit()
    return feed


def make_article(db, user, feed, n, *, paywalled=False, score=0.8, **kwargs):
    article = Article(
        user_id=user.id,
        feed_id=feed.id if feed else None,
        title=f"Article {n}",
        link=f"{feed.url if feed else 'https://x.example'}/{n}",
        published_date=utcnow(),
        created_at=kwargs.pop("created_at", utcnow()),
        relevance_score=score,
        summary=f"Summary {n}",
        paywalled=paywalled,
        **kwargs,
    )
    db.add(article)
    db.commit()
    return article


@pytest.fixture
def reader(db_session):
    return make_user(db_session, 1)


@pytest.fixture
def other_reader(db_session):
    return make_user(db_session, 2)


class TestSubscriptionSwitch:
    def test_switch_is_saved_and_shown_only_to_its_owner(
        self, client, db_session, reader, other_reader
    ):
        feed = make_feed(db_session, reader)
        other_feed = make_feed(db_session, other_reader)

        response = client.put(
            f"/api/feeds/{feed.id}",
            json={"is_subscribed": True},
            headers=headers_for(reader),
        )
        assert response.status_code == 200
        assert response.json()["is_subscribed"] is True

        mine = client.get("/api/feeds/", headers=headers_for(reader)).json()
        assert [f["is_subscribed"] for f in mine] == [True]
        theirs = client.get("/api/feeds/", headers=headers_for(other_reader)).json()
        assert [(f["id"], f["is_subscribed"]) for f in theirs] == [
            (other_feed.id, False)
        ]

        # Another reader cannot switch someone else's feed
        response = client.put(
            f"/api/feeds/{feed.id}",
            json={"is_subscribed": False},
            headers=headers_for(other_reader),
        )
        assert response.status_code == 404
        db_session.refresh(feed)
        assert feed.is_subscribed is True

    def test_editing_a_feed_keeps_the_subscription(self, client, db_session, reader):
        feed = make_feed(db_session, reader, subscribed=True)
        response = client.put(
            f"/api/feeds/{feed.id}",
            json={"title": "Renamed"},
            headers=headers_for(reader),
        )
        assert response.json()["is_subscribed"] is True


class TestPaywallMark:
    def test_mark_is_dropped_only_for_the_subscriber(
        self, client, db_session, reader, other_reader
    ):
        """Two readers follow the same address; only one subscribes."""
        feed = make_feed(db_session, reader)
        other_feed = make_feed(db_session, other_reader)
        mine = make_article(db_session, reader, feed, 1, paywalled=True)
        theirs = make_article(db_session, other_reader, other_feed, 1, paywalled=True)

        client.put(
            f"/api/feeds/{feed.id}",
            json={"is_subscribed": True},
            headers=headers_for(reader),
        )

        listed = client.get("/api/articles/", headers=headers_for(reader)).json()
        assert [a["is_paywalled"] for a in listed] == [False]
        single = client.get(f"/api/articles/{mine.id}", headers=headers_for(reader))
        assert single.json()["is_paywalled"] is False

        listed = client.get("/api/articles/", headers=headers_for(other_reader)).json()
        assert [a["is_paywalled"] for a in listed] == [True]
        single = client.get(
            f"/api/articles/{theirs.id}", headers=headers_for(other_reader)
        )
        assert single.json()["is_paywalled"] is True

        # Turning the switch off brings the mark back
        client.put(
            f"/api/feeds/{feed.id}",
            json={"is_subscribed": False},
            headers=headers_for(reader),
        )
        listed = client.get("/api/articles/", headers=headers_for(reader)).json()
        assert [a["is_paywalled"] for a in listed] == [True]

    def test_free_articles_carry_no_mark(self, client, db_session, reader):
        feed = make_feed(db_session, reader)
        make_article(db_session, reader, feed, 1)
        listed = client.get("/api/articles/", headers=headers_for(reader)).json()
        assert [a["is_paywalled"] for a in listed] == [False]


class TestLead:
    def test_free_article_leads_before_a_better_rated_paywalled_one(
        self, db_session, reader
    ):
        paid = make_feed(db_session, reader)
        free = make_feed(db_session, reader, url="https://free.example/rss")
        locked = make_article(db_session, reader, paid, 1, paywalled=True, score=0.95)
        open_one = make_article(db_session, reader, free, 2, score=0.7)

        detector = DuplicateDetector(db_session)
        assert detector._select_best_original(locked, [(open_one, 0.9)]) is open_one

    def test_subscribed_paywalled_article_ranks_like_a_free_one(
        self, db_session, reader
    ):
        paid = make_feed(db_session, reader, subscribed=True)
        free = make_feed(db_session, reader, url="https://free.example/rss")
        subscribed = make_article(
            db_session, reader, paid, 1, paywalled=True, score=0.9
        )
        open_one = make_article(db_session, reader, free, 2, score=0.7)

        detector = DuplicateDetector(db_session)
        assert detector._select_best_original(open_one, [(subscribed, 0.9)]) is (
            subscribed
        )
        assert lead_key(subscribed)[0] == lead_key(open_one)[0]

    def test_subscribing_repicks_the_lead_of_a_story_not_shown_yet(
        self, client, db_session, reader
    ):
        paid = make_feed(db_session, reader)
        free = make_feed(db_session, reader, url="https://free.example/rss")
        locked = make_article(db_session, reader, paid, 1, paywalled=True, score=0.9)
        lead = make_article(db_session, reader, free, 2, score=0.7)
        locked.is_duplicate, locked.duplicate_of_id = True, lead.id
        # A story that is already in a newspaper keeps its lead
        shown_locked = make_article(
            db_session, reader, paid, 3, paywalled=True, score=0.9
        )
        shown_lead = make_article(
            db_session,
            reader,
            free,
            4,
            score=0.7,
            newspaper_appearances={utcnow().date().isoformat(): "today"},
        )
        shown_locked.is_duplicate, shown_locked.duplicate_of_id = True, shown_lead.id
        db_session.commit()

        client.put(
            f"/api/feeds/{paid.id}",
            json={"is_subscribed": True},
            headers=headers_for(reader),
        )

        for a in (locked, lead, shown_locked, shown_lead):
            db_session.refresh(a)
        assert (locked.is_duplicate, locked.duplicate_of_id) == (False, None)
        assert (lead.is_duplicate, lead.duplicate_of_id) == (True, locked.id)
        assert shown_lead.is_duplicate is False
        assert shown_locked.duplicate_of_id == shown_lead.id

        # Unsubscribing gives the free article the lead back
        assert repick_leads_for_user(db_session, reader.id) == 0
        paid.is_subscribed = False
        db_session.commit()
        assert repick_leads_for_user(db_session, reader.id) == 1
        db_session.refresh(lead)
        assert lead.is_duplicate is False


class TestOrdering:
    @pytest.mark.asyncio
    async def test_free_article_goes_before_a_similar_paywalled_one(
        self, db_session, reader
    ):
        category = Category(user_id=reader.id, name="News", slug="news")
        db_session.add(category)
        db_session.commit()
        paid = make_feed(db_session, reader)
        free = make_feed(db_session, reader, url="https://free.example/rss")
        locked = make_article(
            db_session,
            reader,
            paid,
            1,
            paywalled=True,
            score=0.85,
            category_id=category.id,
        )
        open_one = make_article(
            db_session, reader, free, 2, score=0.8, category_id=category.id
        )
        important = make_article(
            db_session,
            reader,
            paid,
            3,
            paywalled=True,
            score=0.99,
            category_id=category.id,
        )

        newspaper = await NewspaperGenerator(db_session).generate_newspaper_for_user(
            reader.id
        )
        assert newspaper.structure["today"] == [important.id, open_one.id, locked.id]

    @pytest.mark.asyncio
    async def test_subscribed_articles_are_ordered_by_score(self, db_session, reader):
        category = Category(user_id=reader.id, name="News", slug="news")
        db_session.add(category)
        db_session.commit()
        paid = make_feed(db_session, reader, subscribed=True)
        free = make_feed(db_session, reader, url="https://free.example/rss")
        subscribed = make_article(
            db_session,
            reader,
            paid,
            1,
            paywalled=True,
            score=0.85,
            category_id=category.id,
        )
        open_one = make_article(
            db_session, reader, free, 2, score=0.8, category_id=category.id
        )

        newspaper = await NewspaperGenerator(db_session).generate_newspaper_for_user(
            reader.id
        )
        assert newspaper.structure["today"] == [subscribed.id, open_one.id]


class TestWorthSubscribing:
    def met(self, db, user, feed, n, **kwargs):
        """A paywalled article the reader opened"""
        return make_article(db, user, feed, n, paywalled=True, is_read=True, **kwargs)

    def test_names_the_source_with_most_opened_or_leading_paywalled_articles(
        self, client, db_session, reader, other_reader
    ):
        daily = make_feed(db_session, reader, source="Paid Daily")
        weekly = make_feed(
            db_session, reader, url="https://weekly.example/rss", source="Weekly"
        )
        subscribed = make_feed(
            db_session,
            reader,
            url="https://sub.example/rss",
            source="Mine",
            subscribed=True,
        )
        # Paid Daily: one opened, one that led a story, one only fetched
        self.met(db_session, reader, daily, 1)
        make_article(
            db_session,
            reader,
            daily,
            2,
            paywalled=True,
            newspaper_appearances={"2026-12-26": "today"},
        )
        make_article(db_session, reader, daily, 3, paywalled=True)
        # Weekly: one opened, one opened long ago, one free one opened
        self.met(db_session, reader, weekly, 1)
        self.met(
            db_session, reader, weekly, 2, created_at=utcnow() - timedelta(days=40)
        )
        make_article(db_session, reader, weekly, 3, is_read=True)
        # A source the reader subscribes to does not count
        for n in range(5):
            self.met(db_session, reader, subscribed, n)
        # Another reader's articles do not count
        theirs = make_feed(
            db_session, other_reader, url="https://weekly.example/rss", source="Weekly"
        )
        for n in range(5):
            self.met(db_session, other_reader, theirs, n)

        response = client.get(
            "/api/feeds/worth-subscribing", headers=headers_for(reader)
        )
        assert response.status_code == 200
        assert response.json() == {
            "feed_id": daily.id,
            "source": "Paid Daily",
            "article_count": 2,
            "days": 30,
        }

        # Subscribing to it names the next source
        daily.is_subscribed = True
        db_session.commit()
        hint = worth_subscribing(db_session, reader.id)
        assert (hint.source, hint.article_count) == ("Weekly", 1)

        other = client.get(
            "/api/feeds/worth-subscribing", headers=headers_for(other_reader)
        ).json()
        assert (other["feed_id"], other["article_count"]) == (theirs.id, 5)

    def test_equal_counts_choose_a_stable_source(self, db_session, reader):
        zeta = make_feed(db_session, reader, source="Zeta")
        alpha = make_feed(
            db_session, reader, url="https://a.example/rss", source="Alpha"
        )
        self.met(db_session, reader, zeta, 1)
        self.met(db_session, reader, alpha, 1)
        assert worth_subscribing(db_session, reader.id).feed_id == alpha.id

    def test_nothing_when_there_are_no_paywalled_articles(
        self, client, db_session, reader
    ):
        feed = make_feed(db_session, reader)
        make_article(db_session, reader, feed, 1, is_read=True)
        make_article(db_session, reader, feed, 2, paywalled=True)  # never opened
        response = client.get(
            "/api/feeds/worth-subscribing", headers=headers_for(reader)
        )
        assert response.status_code == 200
        assert response.json() is None
