"""Today across two days.

A story the reader saw, opened or dismissed on an earlier day is not in a
later day's edition: not on Today, not in a section. With few new stories
Today is simply shorter. A story of an earlier edition the reader has not
seen yet can still come, a story with a real update comes back, and within
one day seen stories keep their places until new ones replace them.

The day is the server's local day, the one the edition uses. The tests run in
a time zone away from UTC, so that the local midnight is not the UTC one.
"""

import time
from datetime import UTC, date, datetime, timedelta

import pytest

from app.core.clock import local_day_start, utcnow
from app.models.article import Article
from app.models.category import Category
from app.models.newspaper import Newspaper
from app.services.newspaper_generator import NewspaperGenerator


@pytest.fixture(autouse=True)
def berlin(monkeypatch):
    """The server's local time is Berlin's."""
    monkeypatch.setenv("TZ", "Europe/Berlin")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


@pytest.fixture
def day2() -> date:
    """Today, the second day."""
    return datetime.now().date()


@pytest.fixture
def day1(day2) -> date:
    """Yesterday, the first day."""
    return day2 - timedelta(days=1)


@pytest.fixture
def midnight(day2) -> datetime:
    """The local midnight between the two days, as stored (naive UTC)."""
    return local_day_start(day2)


@pytest.fixture
def tech(db_session, test_user) -> Category:
    category = Category(user_id=test_user.id, name="Tech", slug="tech", display_order=1)
    db_session.add(category)
    db_session.commit()
    return category


def make_article(db, user, category, name, score=0.75, **fields) -> Article:
    article = Article(
        user_id=user.id,
        category_id=category.id if category else None,
        title=name,
        link=f"https://example.com/{name}",
        published_date=utcnow(),
        created_at=utcnow(),
        relevance_score=score,
        summary="Summary",
        **{"is_duplicate": False, **fields},
    )
    db.add(article)
    db.commit()
    return article


def deal_with(db, article: Article, at: datetime, state: str = "is_shown") -> None:
    """The reader saw, opened or dismissed the article at this moment."""
    setattr(article, state, True)
    if state == "is_read":
        article.is_shown = True  # read implies seen
    article.seen_at = at
    db.commit()


async def build(db, user, day: date, times: int = 1) -> Newspaper:
    """Put the day's edition together, as often as the day's rebuilds do."""
    for _ in range(times):
        paper = await NewspaperGenerator(db).generate_newspaper_for_user(user.id, day)
    return paper


def everywhere(paper: Newspaper) -> set[int]:
    ids = set(paper.structure["today"])
    for section in paper.structure["categories"].values():
        ids.update(section)
    return ids


class TestEarlierDay:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("state", ["is_shown", "is_read", "is_dismissed"])
    async def test_dealt_with_on_an_earlier_day_is_not_in_the_next_edition(
        self, db_session, test_user, tech, day1, day2, midnight, state
    ):
        a = make_article(db_session, test_user, tech, "a", 0.8)
        b = make_article(db_session, test_user, tech, "b", 0.75)
        await build(db_session, test_user, day1, times=2)
        deal_with(db_session, a, midnight - timedelta(hours=2), state)
        yesterday = await build(db_session, test_user, day1, times=2)
        assert a.id in everywhere(yesterday)  # nothing of the day is lost
        before = yesterday.structure

        paper = await build(db_session, test_user, day2)  # just after midnight
        assert a.id not in everywhere(paper)
        assert paper.structure["today"] == [b.id]

        paper = await build(db_session, test_user, day2, times=3)  # the day's rebuilds
        assert a.id not in everywhere(paper)
        assert paper.structure["today"] == [b.id]

        stored = (
            db_session.query(Newspaper)
            .filter(Newspaper.user_id == test_user.id, Newspaper.date == day1)
            .one()
        )
        assert stored.structure == before

    @pytest.mark.asyncio
    async def test_few_new_stories_make_today_shorter(
        self, db_session, test_user, tech, day1, day2, midnight
    ):
        # A 0.7-0.8 section has four places on Today
        old = [
            make_article(db_session, test_user, tech, f"old-{i}", 0.78)
            for i in range(4)
        ]
        first = await build(db_session, test_user, day1)
        assert set(first.structure["today"]) == {a.id for a in old}
        for a in old[:3]:
            deal_with(db_session, a, midnight - timedelta(hours=5))
        new = make_article(db_session, test_user, tech, "new", 0.72)

        paper = await build(db_session, test_user, day2, times=2)

        # Not filled up with the three seen ones: only what may be on Today
        assert paper.structure["today"] == [old[3].id, new.id]
        assert everywhere(paper) == {old[3].id, new.id}

    @pytest.mark.asyncio
    async def test_unseen_story_of_an_earlier_edition_can_come(
        self, db_session, test_user, tech, day1, day2
    ):
        unseen = make_article(db_session, test_user, tech, "unseen", 0.8)
        yesterday = await build(db_session, test_user, day1, times=2)
        assert yesterday.structure["today"] == [unseen.id]

        paper = await build(db_session, test_user, day2, times=2)

        assert paper.structure["today"] == [unseen.id]

    @pytest.mark.asyncio
    async def test_story_with_an_update_comes_back_as_update(
        self, authenticated_client, db_session, test_user, tech, day1, midnight
    ):
        seen = make_article(db_session, test_user, tech, "seen", 0.8)
        await build(db_session, test_user, day1)
        deal_with(db_session, seen, midnight - timedelta(hours=3), "is_read")
        update = make_article(
            db_session,
            test_user,
            tech,
            "update",
            0.8,
            is_duplicate=True,
            duplicate_of_id=seen.id,
            update_of_id=seen.id,
        )

        paper = authenticated_client.get("/api/newspapers/today?fresh=true").json()
        assert paper["structure"]["today"] == [update.id]
        cards = authenticated_client.get(
            f"/api/newspapers/{paper['id']}/articles", params={"section": "today"}
        ).json()

        assert [c["id"] for c in cards] == [update.id]
        assert cards[0]["update_of"]["id"] == seen.id

    @pytest.mark.asyncio
    async def test_update_counts_only_from_the_update_on(
        self, db_session, test_user, tech, day1, day2, midnight
    ):
        earlier = make_article(db_session, test_user, tech, "earlier", 0.8)
        deal_with(db_session, earlier, midnight - timedelta(days=1, hours=1))
        update = make_article(
            db_session,
            test_user,
            tech,
            "update",
            0.8,
            is_duplicate=True,
            duplicate_of_id=earlier.id,
            update_of_id=earlier.id,
        )
        await build(db_session, test_user, day1)

        # The update itself was seen yesterday: the story stays away
        deal_with(db_session, update, midnight - timedelta(minutes=30))
        paper = await build(db_session, test_user, day2, times=2)
        assert everywhere(paper) == set()

    @pytest.mark.asyncio
    async def test_loosely_related_story_seen_on_an_earlier_day_stays_away(
        self, db_session, test_user, tech, day1, day2, midnight
    ):
        regular = make_article(db_session, test_user, tech, "regular", 0.95)
        loose = make_article(db_session, test_user, tech, "loose", 0.5)
        yesterday = await build(db_session, test_user, day1)
        assert yesterday.structure["widening"] == [loose.id]
        deal_with(db_session, loose, midnight - timedelta(hours=1))
        make_article(db_session, test_user, tech, "other-loose", 0.45)

        paper = await build(db_session, test_user, day2, times=2)

        assert loose.id not in paper.structure["widening"]
        assert loose.id not in everywhere(paper)
        assert regular.id in paper.structure["today"]


class TestSameDay:
    @pytest.mark.asyncio
    async def test_seen_stories_keep_places_until_new_ones_replace_them(
        self, db_session, test_user, tech, day2, midnight
    ):
        stories = [
            make_article(db_session, test_user, tech, f"s-{i}", 0.75 + i * 0.01)
            for i in range(4)
        ]
        await build(db_session, test_user, day2)
        for a in stories:
            deal_with(db_session, a, midnight + timedelta(hours=1))

        paper = await build(db_session, test_user, day2, times=2)
        assert set(paper.structure["today"]) == {a.id for a in stories}

        new = make_article(db_session, test_user, tech, "new", 0.76)
        paper = await build(db_session, test_user, day2)

        assert paper.structure["today"][0] == new.id
        assert stories[0].id not in paper.structure["today"]  # the lowest rated
        assert paper.structure["categories"]["tech"] == [stories[0].id]

    @pytest.mark.asyncio
    async def test_seen_after_midnight_before_the_first_build_stays_for_the_day(
        self, db_session, test_user, tech, day1, day2, midnight
    ):
        # The reader still has yesterday's page open, just after midnight
        a = make_article(db_session, test_user, tech, "a", 0.8)
        await build(db_session, test_user, day1)
        seen_at = midnight + timedelta(minutes=30)
        assert seen_at.date() == day1  # in UTC it is still the day before
        deal_with(db_session, a, seen_at)

        for _ in range(3):
            paper = await build(db_session, test_user, day2)
            assert paper.structure["today"] == [a.id]

    @pytest.mark.asyncio
    async def test_seen_just_before_midnight_stays_away_from_the_first_build(
        self, db_session, test_user, tech, day1, day2, midnight
    ):
        a = make_article(db_session, test_user, tech, "a", 0.8)
        await build(db_session, test_user, day1)
        deal_with(db_session, a, midnight - timedelta(minutes=1))

        paper = await build(db_session, test_user, day2, times=3)

        assert a.id not in everywhere(paper)

    @pytest.mark.asyncio
    async def test_seen_after_the_first_build_of_the_day_stays(
        self, db_session, test_user, tech, day1, day2, midnight
    ):
        # Shown yesterday and in the first edition after midnight, seen today
        a = make_article(db_session, test_user, tech, "a", 0.8)
        await build(db_session, test_user, day1)
        paper = await build(db_session, test_user, day2)
        assert paper.structure["today"] == [a.id]
        deal_with(db_session, a, midnight + timedelta(minutes=10))

        paper = await build(db_session, test_user, day2, times=3)

        assert paper.structure["today"] == [a.id]


class TestSeenTime:
    def test_local_day_start_is_the_local_midnight(self, day2, midnight):
        local = midnight.replace(tzinfo=UTC).astimezone()
        assert local.date() == day2
        assert (local.hour, local.minute) == (0, 0)
        assert midnight.date() == day2 - timedelta(days=1)  # Berlin is ahead of UTC

    def test_marking_seen_records_the_first_time_only(
        self, authenticated_client, db_session, test_user, tech
    ):
        a = make_article(db_session, test_user, tech, "a")
        earlier = utcnow() - timedelta(days=2)
        b = make_article(db_session, test_user, tech, "b", seen_at=earlier)

        authenticated_client.post(
            "/api/articles/mark-shown", json={"article_ids": [a.id, b.id]}
        )

        db_session.refresh(a)
        db_session.refresh(b)
        assert a.seen_at is not None
        assert abs(a.seen_at - utcnow()) < timedelta(minutes=1)
        assert b.seen_at == earlier

    def test_opening_records_the_time(
        self, authenticated_client, db_session, test_user, tech
    ):
        a = make_article(db_session, test_user, tech, "a")

        authenticated_client.post(f"/api/articles/{a.id}/open")

        db_session.refresh(a)
        assert a.seen_at is not None

    def test_marking_read_records_the_time(
        self, authenticated_client, db_session, test_user, tech
    ):
        a = make_article(db_session, test_user, tech, "a")
        b = make_article(db_session, test_user, tech, "b")

        authenticated_client.put(f"/api/articles/{a.id}", json={"is_read": True})
        authenticated_client.post("/api/articles/mark-all-read")

        db_session.refresh(a)
        db_session.refresh(b)
        assert a.seen_at is not None
        assert b.seen_at is not None and b.is_shown is True

    def test_dismissing_records_the_time_and_bringing_back_keeps_it(
        self, authenticated_client, db_session, test_user, tech
    ):
        lead = make_article(db_session, test_user, tech, "lead", 0.8)
        other = make_article(
            db_session,
            test_user,
            tech,
            "other",
            0.7,
            is_duplicate=True,
            duplicate_of_id=lead.id,
        )

        authenticated_client.put(
            f"/api/articles/{lead.id}", json={"is_dismissed": True}
        )
        db_session.refresh(lead)
        db_session.refresh(other)
        assert lead.seen_at is not None
        assert other.seen_at is not None  # the whole story
        dismissed_at = lead.seen_at

        authenticated_client.put(
            f"/api/articles/{lead.id}", json={"is_dismissed": False}
        )
        db_session.refresh(lead)
        assert lead.seen_at == dismissed_at
