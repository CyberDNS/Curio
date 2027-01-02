"""Rating articles of several users in one run."""

import json
import re
import socket
from datetime import timedelta
from unittest.mock import AsyncMock, Mock, patch

import pytest
from sqlalchemy.orm import Session, sessionmaker

from app.core.clock import utcnow
from app.models.article import Article
from app.models.category import Category
from app.models.settings import UserSettings
from app.models.user import User
from app.services import llm_processor
from app.services.llm_processor import LLMProcessor
from app.services.rate_limiter import (
    TokenBucketRateLimiter,
    estimate_request_tokens,
    estimate_tokens,
)


def answer(content: dict):
    return Mock(choices=[Mock(message=Mock(content=json.dumps(content)))], usage=None)


def user_prompt(kwargs) -> str:
    return kwargs["messages"][1]["content"]


def article_title(kwargs) -> str:
    return re.search(r"^Title: (.*)$", user_prompt(kwargs), re.MULTILINE).group(1)


def offered_category_ids(kwargs) -> list[int]:
    return [int(i) for i in re.findall(r"\(ID: (\d+)\)", user_prompt(kwargs))]


@pytest.fixture(autouse=True)
def token_limit(monkeypatch):
    """A limiter of these tests' own: the token limit still applies, but these
    runs neither wait for it nor use up what other tests share."""
    monkeypatch.setattr(
        llm_processor, "_shared_rate_limiter", TokenBucketRateLimiter(10_000_000)
    )


@pytest.fixture
def make_user(db_session):
    def make(name: str, interests: str | None, categories: list[str]) -> User:
        user = User(email=f"{name}@example.com", sub=f"sub-{name}", name=name)
        db_session.add(user)
        db_session.flush()
        if interests:
            db_session.add(
                UserSettings(
                    user_id=user.id, key="llm_selection_prompt", value=interests
                )
            )
        for category in categories:
            db_session.add(
                Category(
                    user_id=user.id,
                    name=category,
                    slug=f"{name}-{category}".lower(),
                    description=f"{category} news",
                )
            )
        db_session.commit()
        return user

    return make


@pytest.fixture
def add_articles(db_session):
    def add(user: User, count: int, age: timedelta = timedelta(0)) -> list[int]:
        articles = [
            Article(
                user_id=user.id,
                title=f"{user.name} article {i}",
                link=f"https://example.com/{user.name}/{age.days}/{i}",
                description="Description",
                created_at=utcnow() - age,
            )
            for i in range(count)
        ]
        db_session.add_all(articles)
        db_session.commit()
        return [a.id for a in articles]

    return add


@pytest.fixture
def alice(make_user):
    return make_user("alice", "Alice likes astronomy", ["Space", "Science"])


@pytest.fixture
def bob(make_user):
    return make_user("bob", "Bob likes football", ["Sports"])


def categories_of(db_session, user: User) -> set[int]:
    return {
        c.id for c in db_session.query(Category).filter(Category.user_id == user.id)
    }


async def run(processor: LLMProcessor, side_effect, **kwargs):
    """Process with the model mocked; duplicate checks are left out."""
    create = AsyncMock(side_effect=side_effect)
    with (
        patch.object(processor.client.chat.completions, "create", create),
        patch.object(
            processor.duplicate_detector,
            "process_article_for_duplicates",
            AsyncMock(return_value=None),
        ),
    ):
        processed = await processor.process_articles(**kwargs)
    return processed, create


def rate_with_first_offered_category(**kwargs):
    offered = offered_category_ids(kwargs)
    return answer(
        {
            "title": article_title(kwargs),
            "summary": "Summary",
            "category_id": offered[0] if offered else None,
            "relevance_score": 0.7,
        }
    )


async def test_each_user_gets_own_interests_and_categories(
    db_session, alice, bob, add_articles
):
    add_articles(alice, 3)
    add_articles(bob, 3)
    alice_categories = categories_of(db_session, alice)
    bob_categories = categories_of(db_session, bob)

    processed, create = await run(
        LLMProcessor(db_session), rate_with_first_offered_category
    )

    assert processed == 6
    for call in create.call_args_list:
        prompt = user_prompt(call.kwargs)
        offered = set(offered_category_ids(call.kwargs))
        if article_title(call.kwargs).startswith("alice"):
            assert "Alice likes astronomy" in prompt
            assert "Bob" not in prompt and "Sports" not in prompt
            assert offered == alice_categories
        else:
            assert "Bob likes football" in prompt
            assert "Alice" not in prompt and "Space" not in prompt
            assert offered == bob_categories

    for article in db_session.query(Article):
        assert article.summary == "Summary"
        assert article.category_id in categories_of(db_session, article.user)


@pytest.fixture
def no_network(monkeypatch):
    """Any attempt to open a connection fails, as in a closed network."""

    def refuse(*args, **kwargs):
        raise OSError("network is unreachable")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)


def test_length_estimate_needs_no_download(no_network):
    short = estimate_tokens("A short sentence.")
    long = estimate_tokens("A short sentence. " * 100)
    assert short > 0
    assert long > short
    assert estimate_tokens("") == 0
    assert estimate_request_tokens("system", "user") > 0


async def test_rating_works_without_network(
    db_session, alice, add_articles, no_network
):
    add_articles(alice, 2)

    processed, _ = await run(LLMProcessor(db_session), rate_with_first_offered_category)

    assert processed == 2
    assert all(a.summary == "Summary" for a in db_session.query(Article))


async def test_category_of_another_user_is_rejected(
    db_session, alice, bob, add_articles
):
    bob_ids = add_articles(bob, 2)
    alice_category = min(categories_of(db_session, alice))

    def foreign_category(**kwargs):
        return answer(
            {"summary": "S", "category_id": alice_category, "relevance_score": 0.5}
        )

    processed, _ = await run(LLMProcessor(db_session), foreign_category)

    assert processed == 2
    for article_id in bob_ids:
        article = db_session.get(Article, article_id)
        assert article.summary == "S"
        assert article.category_id is None


async def test_user_without_prompt_gets_default(
    db_session, make_user, alice, add_articles
):
    carol = make_user("carol", None, [])
    add_articles(carol, 1)
    add_articles(alice, 1)

    _, create = await run(LLMProcessor(db_session), rate_with_first_offered_category)

    prompts = {
        article_title(c.kwargs): user_prompt(c.kwargs) for c in create.call_args_list
    }
    assert "informative and well-written" in prompts["carol article 0"]
    assert "Alice likes astronomy" in prompts["alice article 0"]
    assert "informative and well-written" not in prompts["alice article 0"]


async def test_more_than_fifty_articles_in_one_run(
    db_session, alice, bob, add_articles
):
    add_articles(alice, 60)
    add_articles(bob, 60)

    processed, create = await run(
        LLMProcessor(db_session), rate_with_first_offered_category
    )

    assert processed == 120
    assert create.call_count == 120
    assert db_session.query(Article).filter(Article.summary.is_(None)).count() == 0


async def test_users_take_turns(db_session, alice, bob, add_articles):
    add_articles(alice, 40)
    add_articles(bob, 4)

    _, create = await run(LLMProcessor(db_session), rate_with_first_offered_category)

    order = [article_title(c.kwargs) for c in create.call_args_list]
    bob_positions = [i for i, title in enumerate(order) if title.startswith("bob")]
    assert len(bob_positions) == 4
    assert max(bob_positions) < 12


async def test_old_unrated_articles_are_picked_up(db_session, alice, add_articles):
    old_ids = add_articles(alice, 2, age=timedelta(days=3))

    processed, _ = await run(LLMProcessor(db_session), rate_with_first_offered_category)

    assert processed == 2
    for article_id in old_ids:
        assert db_session.get(Article, article_id).summary == "Summary"


async def test_ids_of_several_users_are_rated_per_owner(
    db_session, alice, bob, add_articles
):
    ids = add_articles(alice, 1) + add_articles(bob, 1)

    _, create = await run(
        LLMProcessor(db_session), rate_with_first_offered_category, article_ids=ids
    )

    prompts = {
        article_title(c.kwargs): user_prompt(c.kwargs) for c in create.call_args_list
    }
    assert "Alice likes astronomy" in prompts["alice article 0"]
    assert "Bob likes football" in prompts["bob article 0"]


async def test_article_rated_meanwhile_is_skipped(db_session, alice, add_articles):
    [article_id] = add_articles(alice, 1)
    processor = LLMProcessor(db_session)
    # Listed as waiting, but another run rated it before its turn came
    db_session.get(Article, article_id).summary = "Already rated"
    db_session.commit()

    with patch.object(
        processor, "_waiting_article_ids", return_value={alice.id: [article_id]}
    ):
        processed, create = await run(processor, rate_with_first_offered_category)

    assert processed == 0
    assert create.call_count == 0
    assert db_session.get(Article, article_id).summary == "Already rated"


class TestFailuresStayIsolated:
    def assert_others_rated(self, db_session, broken_title: str):
        for article in db_session.query(Article):
            if article.title == broken_title:
                assert article.summary is None
            else:
                assert article.summary == "Summary", article.title

    async def test_ai_failure(self, db_session, alice, bob, add_articles):
        add_articles(alice, 4)
        add_articles(bob, 4)

        def fail_one(**kwargs):
            if article_title(kwargs) == "alice article 2":
                raise RuntimeError("provider error")
            return rate_with_first_offered_category(**kwargs)

        processed, _ = await run(LLMProcessor(db_session), fail_one)

        assert processed == 7
        self.assert_others_rated(db_session, "alice article 2")

    async def test_database_write_failure(
        self, db_session, db_engine, alice, bob, add_articles
    ):
        add_articles(alice, 4)
        add_articles(bob, 4)

        class FailingSession(Session):
            def commit(self):
                if any(
                    isinstance(o, Article) and o.title == "bob article 1"
                    for o in self.dirty
                ):
                    raise RuntimeError("database write failed")
                super().commit()

        factory = sessionmaker(bind=db_engine, class_=FailingSession, autoflush=False)
        processed, _ = await run(
            LLMProcessor(db_session, session_factory=factory),
            rate_with_first_offered_category,
        )

        assert processed == 7
        self.assert_others_rated(db_session, "bob article 1")

    async def test_duplicate_check_failure(self, db_session, alice, bob, add_articles):
        add_articles(alice, 3)
        add_articles(bob, 3)
        processor = LLMProcessor(db_session)

        async def duplicate_check(article, judge=None):
            if article.title == "alice article 1":
                raise RuntimeError("duplicate check failed")

        with (
            patch.object(
                processor.client.chat.completions,
                "create",
                AsyncMock(side_effect=rate_with_first_offered_category),
            ),
            patch.object(
                processor.duplicate_detector,
                "process_article_for_duplicates",
                side_effect=duplicate_check,
            ),
        ):
            processed = await processor.process_articles()

        # Its rating was saved before the duplicate check failed
        assert processed == 6
        self.assert_others_rated(db_session, broken_title="")

    async def test_embedding_failure(self, db_session, alice, bob, add_articles):
        add_articles(alice, 3)
        add_articles(bob, 3)
        processor = LLMProcessor(db_session)

        async def embed(model, input):
            if input.startswith("bob article 2"):
                raise RuntimeError("embedding failed")
            return Mock(data=[Mock(embedding=[1.0, float(len(input))])])

        with (
            patch.object(
                processor.client.chat.completions,
                "create",
                AsyncMock(side_effect=rate_with_first_offered_category),
            ),
            patch.object(
                processor.duplicate_detector.client.embeddings,
                "create",
                side_effect=embed,
            ),
        ):
            processed = await processor.process_articles()

        assert processed == 6
        self.assert_others_rated(db_session, broken_title="")
        for article in db_session.query(Article):
            has_embedding = article.title_embedding is not None
            assert has_embedding == (article.title != "bob article 2")

    async def test_downvote_failure(self, db_session, alice, bob, add_articles):
        add_articles(alice, 3)
        add_articles(bob, 3)

        with patch(
            "app.services.llm_processor.DownvoteHandler.apply_downvote_penalty",
            side_effect=RuntimeError("downvote failed"),
        ):
            processed, _ = await run(
                LLMProcessor(db_session), rate_with_first_offered_category
            )

        assert processed == 6
        self.assert_others_rated(db_session, broken_title="")

    async def test_settings_failure_of_one_user(
        self, db_session, alice, bob, add_articles
    ):
        add_articles(alice, 3)
        add_articles(bob, 3)
        processor = LLMProcessor(db_session)
        load = processor._load_user_context

        def broken_for_alice(user_id):
            if user_id == alice.id:
                raise RuntimeError("settings could not be loaded")
            return load(user_id)

        with patch.object(
            processor, "_load_user_context", side_effect=broken_for_alice
        ):
            processed, _ = await run(processor, rate_with_first_offered_category)

        assert processed == 3
        for article in db_session.query(Article):
            if article.user_id == alice.id:
                assert article.summary is None
            else:
                assert article.summary == "Summary"
