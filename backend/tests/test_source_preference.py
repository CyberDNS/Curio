"""The sources a reader prefers lead their stories, per reader."""

import pytest

from app.core.auth import create_access_token
from app.core.clock import utcnow
from app.models.article import Article
from app.models.category import Category
from app.models.feed import Feed
from app.models.user import User
from app.services.duplicate_detector import DuplicateDetector
from app.services.newspaper_generator import NewspaperGenerator
from app.services.source_preference import preference_level, source_preferences

ALPHA = "https://alpha.example/feed.xml"
BETA = "https://beta.example/feed.xml"


def headers_for(user: User) -> dict:
    return {"Authorization": f"Bearer {create_access_token(data={'sub': user.id})}"}


class Reader:
    """A reader with their own copy of the feeds Alpha and Beta"""

    counter = 0

    def __init__(self, db, n: int):
        self.db = db
        self.user = User(
            email=f"reader{n}@example.com", sub=f"reader-{n}", name=f"Reader {n}"
        )
        db.add(self.user)
        db.commit()
        self.category = Category(user_id=self.user.id, name="News", slug="news")
        self.alpha = Feed(user_id=self.user.id, url=ALPHA, source_title="Alpha")
        self.beta = Feed(user_id=self.user.id, url=BETA, source_title="Beta")
        db.add_all([self.category, self.alpha, self.beta])
        db.commit()

    @property
    def id(self) -> int:
        return self.user.id

    def article(self, feed: Feed, *, score=0.5, **kwargs) -> Article:
        Reader.counter += 1
        n = Reader.counter
        article = Article(
            user_id=self.id,
            feed_id=feed.id,
            category_id=self.category.id,
            title=f"Article {n}",
            link=f"{feed.url}/{n}",
            published_date=utcnow(),
            created_at=utcnow(),
            relevance_score=score,
            summary=f"Summary {n}",
            **kwargs,
        )
        self.db.add(article)
        self.db.commit()
        return article

    def opened(self, feed: Feed, count: int) -> None:
        """Earlier articles of the feed the reader clicked through to"""
        for _ in range(count):
            self.article(feed, opened_at=utcnow(), is_read=True)

    def downvoted(self, feed: Feed, count: int) -> None:
        for _ in range(count):
            self.article(feed, user_vote=-1, vote_updated_at=utcnow())

    def story(self) -> tuple[Article, Article]:
        """One subject from both sources: Alpha has the higher score and leads"""
        lead = self.article(self.alpha, score=0.9)
        other = self.article(
            self.beta, score=0.7, is_duplicate=True, duplicate_of_id=lead.id
        )
        return lead, other

    def lead_of(self, *articles: Article) -> Article:
        for a in articles:
            self.db.refresh(a)
        leads = [a for a in articles if not a.is_duplicate]
        assert len(leads) == 1
        assert all(a.duplicate_of_id == leads[0].id for a in articles if a.is_duplicate)
        return leads[0]

    async def newspaper(self):
        return await NewspaperGenerator(self.db).generate_newspaper_for_user(self.id)


@pytest.fixture
def anna(db_session):
    return Reader(db_session, 1)


@pytest.fixture
def ben(db_session):
    return Reader(db_session, 2)


class TestPreferenceLevel:
    def test_one_open_does_not_make_a_source_preferred(self):
        assert preference_level(opened=0, downvoted=0) == 0
        assert preference_level(opened=1, downvoted=0) == 0

    def test_a_handful_of_opens_does(self):
        assert preference_level(opened=2, downvoted=0) > 0
        assert preference_level(opened=3, downvoted=0) > 0
        assert preference_level(opened=5, downvoted=0) > (
            preference_level(opened=2, downvoted=0)
        )

    def test_sources_opened_about_as_often_are_equal(self):
        assert preference_level(opened=30, downvoted=0) == (
            preference_level(opened=20, downvoted=0)
        )
        assert preference_level(opened=40, downvoted=0) > (
            preference_level(opened=10, downvoted=0)
        )

    def test_down_votes_make_a_source_disliked(self):
        assert preference_level(opened=0, downvoted=1) == 0
        assert preference_level(opened=0, downvoted=3) < 0
        assert preference_level(opened=2, downvoted=2) == 0

    def test_only_the_readers_own_articles_count(self, anna, ben):
        anna.opened(anna.beta, 3)
        ben.downvoted(ben.beta, 4)
        assert source_preferences(anna.db, anna.id) == {anna.beta.id: 1}
        assert source_preferences(ben.db, ben.id)[ben.beta.id] < 0
        assert source_preferences(anna.db, anna.id).get(anna.alpha.id) is None


class TestStoryLead:
    @pytest.mark.asyncio
    async def test_two_readers_with_different_histories_get_different_leads(
        self, anna, ben
    ):
        anna.opened(anna.beta, 3)
        ben.opened(ben.alpha, 3)
        anna_story = anna.story()
        ben_story = ben.story()

        anna_paper = await anna.newspaper()
        ben_paper = await ben.newspaper()

        assert anna.lead_of(*anna_story).feed_id == anna.beta.id
        assert ben.lead_of(*ben_story).feed_id == ben.alpha.id
        assert anna_story[1].id in anna_paper.structure["today"]
        assert anna_story[0].id not in anna_paper.structure["today"]
        assert ben_story[0].id in ben_paper.structure["today"]

    @pytest.mark.asyncio
    async def test_a_handful_of_opens_moves_a_busy_source_to_the_lead(self, anna):
        # Beta sends hundreds of articles; the reader opened a few of them
        anna.db.add_all(
            Article(
                user_id=anna.id,
                feed_id=anna.beta.id,
                category_id=anna.category.id,
                title=f"Busy {n}",
                link=f"{BETA}/busy-{n}",
                created_at=utcnow(),
                relevance_score=0.3,
                summary="Busy",
                opened_at=utcnow() if n < 4 else None,
            )
            for n in range(400)
        )
        anna.db.commit()
        # Alpha is quiet and never opened
        anna.article(anna.alpha)
        story = anna.story()

        await anna.newspaper()

        assert anna.lead_of(*story).feed_id == anna.beta.id

    @pytest.mark.asyncio
    async def test_one_open_of_a_busy_source_does_not_move_the_lead(self, anna):
        anna.db.add_all(
            Article(
                user_id=anna.id,
                feed_id=anna.beta.id,
                title=f"Busy {n}",
                link=f"{BETA}/busy-{n}",
                created_at=utcnow(),
                opened_at=utcnow() if n == 0 else None,
            )
            for n in range(400)
        )
        anna.db.commit()
        story = anna.story()

        await anna.newspaper()

        assert anna.lead_of(*story) is story[0]

    @pytest.mark.asyncio
    async def test_down_votes_move_the_lead_to_another_source(self, anna):
        anna.downvoted(anna.alpha, 3)
        story = anna.story()
        await anna.newspaper()
        assert anna.lead_of(*story).feed_id == anna.beta.id

    def test_a_new_article_joining_a_story_is_led_by_the_preferred_source(
        self, anna, ben
    ):
        anna.opened(anna.beta, 3)
        anna_alpha = anna.article(anna.alpha, score=0.9)
        anna_beta = anna.article(anna.beta, score=0.7)
        ben_alpha = ben.article(ben.alpha, score=0.9)
        ben_beta = ben.article(ben.beta, score=0.7)

        detector = DuplicateDetector(anna.db)
        assert detector._select_best_original(anna_beta, [(anna_alpha, 0.9)]) is (
            anna_beta
        )
        assert detector._select_best_original(ben_beta, [(ben_alpha, 0.9)]) is (
            ben_alpha
        )

    @pytest.mark.asyncio
    async def test_a_reader_without_history_keeps_the_lead_by_score(self, anna):
        story = anna.story()
        await anna.newspaper()
        assert anna.lead_of(*story) is story[0]

        # One open is no preference yet
        anna.opened(anna.beta, 1)
        await anna.newspaper()
        assert anna.lead_of(*story) is story[0]

    @pytest.mark.asyncio
    async def test_a_free_article_leads_over_a_paywalled_one(self, anna):
        anna.opened(anna.beta, 4)
        free = anna.article(anna.alpha, score=0.6)
        locked = anna.article(
            anna.beta,
            score=0.95,
            paywalled=True,
            is_duplicate=True,
            duplicate_of_id=free.id,
        )
        await anna.newspaper()
        assert anna.lead_of(free, locked) is free

        detector = DuplicateDetector(anna.db)
        assert detector._select_best_original(locked, [(free, 0.9)]) is free

    @pytest.mark.asyncio
    async def test_a_story_in_todays_edition_keeps_its_lead(self, anna):
        story = anna.story()
        paper = await anna.newspaper()
        assert story[0].id in paper.structure["today"]

        anna.opened(anna.beta, 5)
        paper = await anna.newspaper()

        assert anna.lead_of(*story) is story[0]
        assert story[0].id in paper.structure["today"]
        assert story[1].id not in paper.structure["today"]

    @pytest.mark.asyncio
    async def test_one_readers_opens_never_change_another_readers_leads(
        self, anna, ben
    ):
        ben_story = ben.story()
        anna.opened(anna.beta, 6)
        anna.story()

        await anna.newspaper()
        await ben.newspaper()

        assert ben.lead_of(*ben_story) is ben_story[0]


class TestOpenSignal:
    def test_opening_records_the_open_and_marks_read(self, client, anna):
        article = anna.article(anna.alpha)
        response = client.post(
            f"/api/articles/{article.id}/open", headers=headers_for(anna.user)
        )
        assert response.status_code == 200
        assert response.json()["is_read"] is True
        first = response.json()["opened_at"]
        assert first is not None

        # Opening again keeps the first open
        again = client.post(
            f"/api/articles/{article.id}/open", headers=headers_for(anna.user)
        )
        assert again.json()["opened_at"] == first

    def test_another_readers_article_cannot_be_opened(self, client, anna, ben):
        article = anna.article(anna.alpha)
        response = client.post(
            f"/api/articles/{article.id}/open", headers=headers_for(ben.user)
        )
        assert response.status_code == 404
        anna.db.refresh(article)
        assert article.opened_at is None

    def test_mark_all_read_is_no_open(self, client, anna):
        article = anna.article(anna.alpha)
        client.post("/api/articles/mark-all-read", headers=headers_for(anna.user))
        anna.db.refresh(article)
        assert article.is_read is True
        assert article.opened_at is None
        assert source_preferences(anna.db, anna.id) == {}


class TestRelatedArticles:
    def related(self, client, reader, article):
        response = client.get(
            f"/api/articles/{article.id}/related", headers=headers_for(reader.user)
        )
        assert response.status_code == 200
        return [(a["id"], a["leads_story"]) for a in response.json()]

    def test_the_lead_comes_first_and_is_marked(self, client, anna):
        lead = anna.article(anna.alpha, score=0.9)
        second = anna.article(
            anna.beta, score=0.8, is_duplicate=True, duplicate_of_id=lead.id
        )
        third = anna.article(
            anna.beta, score=0.3, is_duplicate=True, duplicate_of_id=lead.id
        )

        assert self.related(client, anna, third) == [
            (lead.id, True),
            (second.id, False),
        ]
        assert self.related(client, anna, lead) == [
            (lead.id, True),
            (second.id, False),
            (third.id, False),
        ]

    def test_an_article_without_a_story_has_no_related_articles(self, client, anna):
        article = anna.article(anna.alpha)
        assert self.related(client, anna, article) == []
