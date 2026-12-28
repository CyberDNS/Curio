"""Curio learns subjects from the articles a reader opens, per reader."""

import json
from datetime import timedelta
from unittest.mock import AsyncMock, Mock, patch

import pytest

from app.core.auth import create_access_token
from app.core.clock import utcnow
from app.core.config import settings
from app.models.article import Article
from app.models.article_open import ArticleOpen
from app.models.newspaper import Newspaper
from app.models.user import User
from app.services import llm_processor
from app.services.article_cleanup import cleanup_old_articles
from app.services.llm_processor import LLMProcessor
from app.services.newspaper_generator import NewspaperGenerator
from app.services.rate_limiter import TokenBucketRateLimiter
from app.services.subject_learning import boost_for_count, prune_opens
from app.services.users import delete_user

# Stand-in embeddings: the first word of a title is its subject
SUBJECTS = {
    "space": [1.0, 0.0, 0.0],
    "football": [0.0, 1.0, 0.0],
    "cooking": [0.0, 0.0, 1.0],
}


def embedding_for(title: str, n: int = 0) -> str:
    """Similar but not identical vectors for articles on one subject."""
    vector = list(SUBJECTS[title.split()[0].lower()])
    vector[(SUBJECTS[title.split()[0].lower()].index(1.0) + 1) % 3] += 0.05 * (n % 4)
    return json.dumps(vector)


def headers_for(user: User) -> dict:
    return {"Authorization": f"Bearer {create_access_token(data={'sub': user.id})}"}


def answer(score: float):
    def respond(**kwargs):
        content = {"title": "Rated", "summary": "Summary", "relevance_score": score}
        return Mock(
            choices=[Mock(message=Mock(content=json.dumps(content)))], usage=None
        )

    return respond


@pytest.fixture(autouse=True)
def token_limit(monkeypatch):
    monkeypatch.setattr(
        llm_processor, "_shared_rate_limiter", TokenBucketRateLimiter(10_000_000)
    )


class Reader:
    counter = 0

    def __init__(self, db, name: str):
        self.db = db
        self.user = User(email=f"{name}@example.com", sub=f"sub-{name}", name=name)
        db.add(self.user)
        db.commit()

    @property
    def id(self) -> int:
        return self.user.id

    @property
    def headers(self) -> dict:
        return headers_for(self.user)

    def article(self, title: str, *, rated=True, age=timedelta(0), **kwargs):
        """An article on the subject named by the title's first word."""
        Reader.counter += 1
        n = Reader.counter
        fields = dict(
            user_id=self.id,
            feed_id=1,
            title=title,
            link=f"https://example.com/{self.id}/{n}",
            published_date=utcnow() - age,
            created_at=utcnow() - age,
        )
        if rated:
            fields.update(
                summary="Summary",
                relevance_score=0.5,
                adjusted_relevance_score=0.5,
                title_embedding=embedding_for(title, n),
            )
        fields.update(kwargs)
        article = Article(**fields)
        self.db.add(article)
        self.db.commit()
        return article

    def opens(self) -> list[ArticleOpen]:
        return self.db.query(ArticleOpen).filter(ArticleOpen.user_id == self.id).all()


@pytest.fixture
def alice(db_session):
    return Reader(db_session, "alice")


@pytest.fixture
def bob(db_session):
    return Reader(db_session, "bob")


def open_articles(client, reader: Reader, *titles: str) -> list[Article]:
    articles = [reader.article(title) for title in titles]
    for article in articles:
        response = client.post(
            f"/api/articles/{article.id}/open", headers=reader.headers
        )
        assert response.status_code == 200
    return articles


async def rate(db_session, article: Article, score: float = 0.5) -> Article:
    """Rate an unrated article the way Curio does, with the AI mocked."""
    processor = LLMProcessor(db_session)

    async def detect(a, judge=None):
        a.title_embedding = embedding_for(a.title, a.id)
        return None

    with (
        patch.object(
            processor.client.chat.completions,
            "create",
            AsyncMock(side_effect=answer(score)),
        ),
        patch.object(
            processor.duplicate_detector,
            "process_article_for_duplicates",
            AsyncMock(side_effect=detect),
        ),
    ):
        await processor.process_articles(article_ids=[article.id])
    db_session.expire_all()
    return db_session.get(Article, article.id)


def test_boost_needs_several_opens_and_has_a_cap():
    assert boost_for_count(0) == 0
    assert boost_for_count(1) == 0
    assert 0 < boost_for_count(2) < settings.OPEN_MAX_BOOST
    assert boost_for_count(3) > boost_for_count(2)
    assert boost_for_count(settings.OPEN_FULL_BOOST_OPENS) == settings.OPEN_MAX_BOOST
    assert boost_for_count(100) == settings.OPEN_MAX_BOOST


async def test_opened_subject_rates_higher_for_that_reader_only(
    client, db_session, alice, bob
):
    open_articles(client, alice, "Space one", "Space two", "Space three")

    for_alice = await rate(db_session, alice.article("Space new", rated=False))
    for_bob = await rate(db_session, bob.article("Space new", rated=False))
    other_subject = await rate(db_session, alice.article("Cooking new", rated=False))

    assert for_alice.relevance_score == 0.5
    assert 0.5 < for_alice.adjusted_relevance_score <= 0.5 + settings.OPEN_MAX_BOOST
    assert for_bob.adjusted_relevance_score == 0.5
    assert other_subject.adjusted_relevance_score == 0.5


async def test_boost_never_passes_the_cap(client, db_session, alice):
    open_articles(client, alice, *(f"Space {i}" for i in range(12)))

    article = await rate(db_session, alice.article("Space new", rated=False))

    assert article.adjusted_relevance_score == pytest.approx(
        0.5 + settings.OPEN_MAX_BOOST
    )


async def test_a_single_open_gives_no_boost(client, db_session, alice):
    open_articles(client, alice, "Space one")

    article = await rate(db_session, alice.article("Space new", rated=False))

    assert article.adjusted_relevance_score == 0.5


async def test_one_story_from_several_sources_counts_once(client, db_session, alice):
    root = alice.article("Space launch")
    other = alice.article("Space launch", is_duplicate=True, duplicate_of_id=root.id)
    for article in (root, other):
        client.post(f"/api/articles/{article.id}/open", headers=alice.headers)

    assert len(alice.opens()) == 1
    article = await rate(db_session, alice.article("Space new", rated=False))
    assert article.adjusted_relevance_score == 0.5


async def test_down_voted_subject_gets_the_penalty_and_no_boost(
    client, db_session, alice
):
    open_articles(client, alice, *(f"Space {i}" for i in range(6)))
    alice.article("Space disliked", user_vote=-1)

    article = await rate(db_session, alice.article("Space new", rated=False))

    assert article.adjusted_relevance_score < 0.5
    assert article.score_adjustment_reason.startswith("Similar to downvoted")


def test_down_voting_an_opened_article_takes_back_its_open(client, alice):
    first, _ = open_articles(client, alice, "Space one", "Space two")

    client.post(f"/api/articles/{first.id}/downvote", headers=alice.headers)

    assert [o.title for o in alice.opens()] == ["Space two"]
    # Opening it again while down-voted teaches nothing
    client.post(f"/api/articles/{first.id}/open", headers=alice.headers)
    assert len(alice.opens()) == 1


async def test_opening_moves_nothing_already_rated(client, db_session, alice):
    rated = [alice.article(f"Space {i}") for i in range(4)]
    newspaper = await NewspaperGenerator(db_session).generate_newspaper_for_user(
        alice.id
    )
    structure = json.dumps(newspaper.structure, sort_keys=True)
    scores = [(a.relevance_score, a.adjusted_relevance_score) for a in rated]

    for article in rated:
        client.post(f"/api/articles/{article.id}/open", headers=alice.headers)

    db_session.expire_all()
    assert [
        (a.relevance_score, a.adjusted_relevance_score)
        for a in (db_session.get(Article, a.id) for a in rated)
    ] == scores
    stored = db_session.get(Newspaper, newspaper.id)
    assert json.dumps(stored.structure, sort_keys=True) == structure


def test_learned_subjects_are_the_readers_own_and_grouped(client, alice, bob):
    open_articles(client, alice, "Space one", "Football one", "Space two")
    open_articles(client, bob, "Cooking one")

    response = client.get("/api/articles/learned-subjects", headers=alice.headers)

    assert response.status_code == 200
    subjects = response.json()
    assert [s["opens"] for s in subjects] == [2, 1]
    assert subjects[0]["example_titles"] == ["Space two", "Space one"]
    assert subjects[0]["last_opened_at"]
    assert subjects[1]["example_titles"] == ["Football one"]
    titles = [t for s in subjects for t in s["example_titles"]]
    assert "Cooking one" not in titles


async def test_boosted_article_is_explained_without_the_ai(client, db_session, alice):
    open_articles(client, alice, "Space one", "Space two", "Space three")
    article = await rate(db_session, alice.article("Space new", rated=False))

    with patch(
        "app.services.downvote_handler.DownvoteHandler.explain_adjustment"
    ) as ai:
        response = client.get(
            f"/api/articles/{article.id}/explain-adjustment", headers=alice.headers
        )

    ai.assert_not_called()
    data = response.json()
    assert data["has_adjustment"] is True
    assert "opened 3 articles" in data["explanation"]


class TestCleanup:
    async def test_opens_outlive_their_articles(self, client, db_session, alice):
        old = [
            alice.article(f"Space old {i}", age=timedelta(days=10)) for i in range(3)
        ]
        for article in old:
            client.post(f"/api/articles/{article.id}/open", headers=alice.headers)

        result = cleanup_old_articles(db_session)

        assert result["deleted_articles"] == 3
        assert len(alice.opens()) == 3
        assert all(o.article_id is None for o in alice.opens())
        article = await rate(db_session, alice.article("Space new", rated=False))
        assert article.adjusted_relevance_score > 0.5

    async def test_recent_down_votes_are_kept(self, client, db_session, alice):
        disliked = alice.article("Space disliked", age=timedelta(days=10), user_vote=-1)
        plain = alice.article("Cooking plain", age=timedelta(days=10))
        too_old = alice.article(
            "Football disliked",
            age=timedelta(days=settings.OPEN_SIGNAL_RETENTION_DAYS + 1),
            user_vote=-1,
        )
        kept_original = alice.article(
            "Space follow-up",
            age=timedelta(days=10),
            user_vote=-1,
            is_duplicate=True,
            duplicate_of_id=plain.id,
        )
        ids = {a.id for a in (disliked, plain, too_old, kept_original)}
        open_articles(client, alice, *(f"Space {i}" for i in range(6)))

        cleanup_old_articles(db_session)

        db_session.expire_all()
        remaining = {a.id for a in db_session.query(Article)} & ids
        assert remaining == {disliked.id, kept_original.id}
        assert db_session.get(Article, kept_original.id).duplicate_of_id is None
        article = await rate(db_session, alice.article("Space new", rated=False))
        assert article.adjusted_relevance_score < 0.5

    def test_opens_past_retention_are_dropped(self, db_session, alice, monkeypatch):
        days = settings.OPEN_SIGNAL_RETENTION_DAYS
        for age in (days + 1, days - 1, 1, 0):
            db_session.add(
                ArticleOpen(
                    user_id=alice.id,
                    title=f"{age} days",
                    opened_at=utcnow() - timedelta(days=age),
                )
            )
        db_session.commit()
        monkeypatch.setattr(settings, "OPEN_SIGNAL_MAX_PER_USER", 2)

        assert prune_opens(db_session) == 2

        assert sorted(o.title for o in alice.opens()) == ["0 days", "1 days"]


def test_deleting_a_user_deletes_their_opens(client, db_session, alice, bob):
    open_articles(client, alice, "Space one")
    open_articles(client, bob, "Space one")

    delete_user(db_session, alice.id)

    assert db_session.query(ArticleOpen).filter_by(user_id=alice.id).count() == 0
    assert len(bob.opens()) == 1
