"""AI usage per user and day, and the optional daily limit."""

import asyncio
import json
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, Mock, patch

import httpx
import openai
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.endpoints import actions
from app.core.auth import create_access_token
from app.core.config import settings
from app.core.database import get_db
from app.models.ai_usage import AIUsage
from app.models.article import Article
from app.models.system_status import SystemStatus
from app.models.user import User
from app.services import ai_usage, llm_processor
from app.services import users as user_service
from app.services.duplicate_detector import DuplicateDetector
from app.services.llm_processor import LLMProcessor
from app.services.rate_limiter import TokenBucketRateLimiter

DAY_1 = datetime(2026, 12, 28, 10, 0)


@pytest.fixture(autouse=True)
def token_limit(monkeypatch):
    monkeypatch.setattr(
        llm_processor, "_shared_rate_limiter", TokenBucketRateLimiter(10_000_000)
    )


@pytest.fixture(autouse=True)
def no_admin_list(monkeypatch):
    """Without OPERATOR_EMAILS the oldest active user is administrator."""
    monkeypatch.setattr(settings, "OPERATOR_EMAILS", "")


@pytest.fixture
def clock(monkeypatch):
    """The day usage is counted on; tests move it forward."""
    now = {"value": DAY_1}
    monkeypatch.setattr(ai_usage, "utcnow", lambda: now["value"])
    return now


@pytest.fixture
def make_user(db_session):
    def make(name: str, limit: int | None = None) -> User:
        user = User(
            email=f"{name}@example.com",
            sub=f"sub-{name}",
            name=name,
            ai_daily_limit=limit,
        )
        db_session.add(user)
        db_session.commit()
        return user

    return make


@pytest.fixture
def add_articles(db_session):
    def add(user: User, count: int) -> list[int]:
        articles = [
            Article(
                user_id=user.id,
                feed_id=1,
                title=f"{user.name} article {i}",
                link=f"https://example.com/{user.name}/{i}",
                description="Description",
                created_at=DAY_1 - timedelta(minutes=count - i),
            )
            for i in range(count)
        ]
        db_session.add_all(articles)
        db_session.commit()
        return [a.id for a in articles]

    return add


def answer(usage=None):
    return Mock(
        choices=[Mock(message=Mock(content=json.dumps({"summary": "Summary"})))],
        usage=usage,
    )


async def run(db_session, side_effect=None, **kwargs) -> tuple[int, LLMProcessor]:
    processor = LLMProcessor(db_session)
    create = AsyncMock(side_effect=side_effect or (lambda **kw: answer()))
    with (
        patch.object(processor.client.chat.completions, "create", create),
        patch.object(
            processor.duplicate_detector,
            "process_article_for_duplicates",
            AsyncMock(return_value=None),
        ),
    ):
        processed = await processor.process_articles(**kwargs)
    return processed, processor


def waiting(db_session, user: User) -> list[str]:
    db_session.expire_all()
    return [
        a.title
        for a in db_session.query(Article)
        .filter(Article.user_id == user.id, Article.summary.is_(None))
        .order_by(Article.id)
    ]


def usage_row(db_session, user: User, day=None) -> AIUsage | None:
    db_session.expire_all()
    return db_session.get(AIUsage, (user.id, day or DAY_1.date()))


class TestLimit:
    async def test_rating_stops_at_the_limit_and_continues_next_day(
        self, db_session, clock, make_user, add_articles
    ):
        alice = make_user("alice")
        add_articles(alice, 5)
        ai_usage.set_default_limit(db_session, 3)

        processed, processor = await run(db_session)

        assert processed == 3
        assert processor.limited_users == {alice.id}
        # Newest first: the two oldest wait, neither failed nor deleted
        assert waiting(db_session, alice) == ["alice article 0", "alice article 1"]
        assert db_session.query(Article).count() == 5
        assert usage_row(db_session, alice).articles == 3

        # A second run the same day rates nothing more
        processed, _ = await run(db_session)
        assert processed == 0
        assert usage_row(db_session, alice).articles == 3

        clock["value"] = DAY_1 + timedelta(days=1)
        processed, processor = await run(db_session)
        assert processed == 2
        assert processor.limited_users == set()
        assert waiting(db_session, alice) == []
        assert (
            usage_row(db_session, alice, (DAY_1 + timedelta(days=1)).date()).articles
            == 2
        )

    async def test_other_users_are_not_affected(
        self, db_session, clock, make_user, add_articles
    ):
        alice = make_user("alice", limit=2)
        bob = make_user("bob")
        add_articles(alice, 5)
        add_articles(bob, 5)

        processed, _ = await run(db_session)

        assert processed == 7
        assert len(waiting(db_session, alice)) == 3
        assert waiting(db_session, bob) == []

    async def test_a_user_at_the_limit_is_no_ai_failure(
        self, db_session, clock, make_user, add_articles
    ):
        alice = make_user("alice", limit=1)
        add_articles(alice, 3)
        await run(db_session)
        await run(db_session)

        status = db_session.get(SystemStatus, 1)
        assert status is None or status.ai_failing_since is None

    async def test_parallel_runs_never_go_past_the_limit(
        self, db_session, clock, monkeypatch, make_user, add_articles
    ):
        monkeypatch.setattr(settings, "LLM_MAX_CONCURRENT", 4)
        monkeypatch.setattr(llm_processor, "_shared_semaphore", asyncio.Semaphore(4))
        alice = make_user("alice", limit=3)
        ids = add_articles(alice, 12)

        async def slow(**kwargs):
            await asyncio.sleep(0.01)
            return answer()

        # Two runs over the same articles, and one over another order of them
        results = await asyncio.gather(
            run(db_session, slow),
            run(db_session, slow),
            run(db_session, slow, article_ids=list(reversed(ids))),
        )

        assert sum(processed for processed, _ in results) == 3
        assert len(waiting(db_session, alice)) == 9
        assert usage_row(db_session, alice).articles == 3

    async def test_no_limit_by_default(
        self, db_session, clock, make_user, add_articles
    ):
        alice = make_user("alice")
        add_articles(alice, 6)

        assert ai_usage.get_default_limit(db_session) is None
        assert ai_usage.daily_limit(db_session, alice.id) is None
        processed, _ = await run(db_session)

        assert processed == 6
        assert usage_row(db_session, alice).articles == 6

    @pytest.mark.parametrize(
        "own,expected", [(None, 2), (4, 4), (ai_usage.NO_DAILY_LIMIT, 6)]
    )
    async def test_exception_wins_over_the_default(
        self, db_session, clock, make_user, add_articles, own, expected
    ):
        ai_usage.set_default_limit(db_session, 2)
        alice = make_user("alice", limit=own)
        add_articles(alice, 6)

        processed, _ = await run(db_session)

        assert processed == expected

    async def test_failed_call_counts_unless_the_provider_was_never_reached(
        self, db_session, clock, make_user, add_articles
    ):
        alice = make_user("alice", limit=5)
        add_articles(alice, 2)
        request = httpx.Request("POST", "https://ai.invalid")
        errors = iter(
            [
                openai.APIConnectionError(request=request),
                openai.InternalServerError(
                    "down", response=httpx.Response(500, request=request), body=None
                ),
            ]
        )

        def fail(**kwargs):
            raise next(errors)

        processed, _ = await run(db_session, fail)

        assert processed == 0
        assert usage_row(db_session, alice).articles == 1


class TestTokens:
    async def test_tokens_are_summed_from_the_reported_usage(
        self, db_session, clock, make_user, add_articles
    ):
        alice = make_user("alice")
        add_articles(alice, 3)

        await run(db_session, lambda **kw: answer(Mock(total_tokens=120)))

        row = usage_row(db_session, alice)
        assert (row.articles, row.tokens) == (3, 360)

    async def test_without_reported_usage_only_articles_count(
        self, db_session, clock, make_user, add_articles
    ):
        alice = make_user("alice")
        add_articles(alice, 2)

        await run(db_session)

        row = usage_row(db_session, alice)
        assert (row.articles, row.tokens) == (2, 0)

    async def test_embedding_tokens_count_for_the_user(
        self, db_session, clock, make_user
    ):
        alice = make_user("alice")
        detector = DuplicateDetector(db_session)
        response = Mock(data=[Mock(embedding=[0.1, 0.2])], usage=Mock(total_tokens=7))
        with patch.object(
            detector.client.embeddings, "create", AsyncMock(return_value=response)
        ):
            await detector.generate_embedding("text", alice.id)

        assert usage_row(db_session, alice).tokens == 7
        assert usage_row(db_session, alice).articles == 0

    async def test_update_check_tokens_count_for_the_user(
        self, db_session, clock, make_user
    ):
        from app.services.llm_processor import AICalls
        from app.services.story_updates import ArticleText

        alice = make_user("alice")
        processor = LLMProcessor(db_session)
        response = Mock(
            choices=[Mock(message=Mock(content='{"update": false}'))],
            usage=Mock(total_tokens=11),
        )
        text = ArticleText(title="t", summary="s")
        with patch.object(
            processor.client.chat.completions,
            "create",
            AsyncMock(return_value=response),
        ):
            await processor._tells_update(text, [text], AICalls(), alice.id)

        assert usage_row(db_session, alice).tokens == 11


def test_usage_by_user_sums_thirty_days(db_session, clock, make_user):
    alice = make_user("alice")
    today = DAY_1.date()
    db_session.add_all(
        [
            AIUsage(user_id=alice.id, day=today, articles=4, tokens=400),
            AIUsage(
                user_id=alice.id, day=today - timedelta(days=29), articles=1, tokens=10
            ),
            AIUsage(
                user_id=alice.id, day=today - timedelta(days=30), articles=50, tokens=5
            ),
        ]
    )
    db_session.commit()

    usage = ai_usage.usage_by_user(db_session)[alice.id]

    assert usage == ai_usage.Usage(
        articles_today=4, tokens_today=400, articles_30_days=5, tokens_30_days=410
    )


def test_deleting_a_user_deletes_their_usage(db_session, clock, make_user):
    alice = make_user("alice")
    db_session.add(AIUsage(user_id=alice.id, day=DAY_1.date(), articles=1, tokens=1))
    db_session.commit()

    user_service.delete_user(db_session, alice.id)

    assert db_session.query(AIUsage).count() == 0


def sign_in_as(client, user: User):
    client.cookies.set("auth_token", create_access_token(data={"sub": user.id}))
    return client


class TestAdministration:
    @pytest.fixture
    def admin(self, make_user):
        return make_user("admin")

    @pytest.fixture
    def reader(self, make_user, admin):
        return make_user("reader")

    def test_users_show_usage_and_limit(self, client, db_session, clock, admin, reader):
        db_session.add(
            AIUsage(user_id=reader.id, day=DAY_1.date(), articles=3, tokens=900)
        )
        db_session.commit()

        users = sign_in_as(client, admin).get("/api/admin/users").json()

        by_email = {u["email"]: u for u in users}
        assert by_email["reader@example.com"]["ai_usage"] == {
            "articles_today": 3,
            "tokens_today": 900,
            "articles_30_days": 3,
            "tokens_30_days": 900,
        }
        assert by_email["admin@example.com"]["ai_usage"]["articles_today"] == 0
        assert by_email["reader@example.com"]["ai_limit"] == {
            "mode": "default",
            "value": None,
            "effective": None,
        }

    def test_default_and_exception(self, client, db_session, admin, reader):
        api = sign_in_as(client, admin)
        assert api.get("/api/admin/ai-limit").json() == {"limit": None}

        assert api.put("/api/admin/ai-limit", json={"limit": 20}).json() == {
            "limit": 20
        }
        assert api.put("/api/admin/ai-limit", json={"limit": 0}).status_code == 422

        r = api.put(
            f"/api/admin/users/{reader.id}/ai-limit", json={"mode": "own", "value": 5}
        )
        assert r.json()["ai_limit"] == {"mode": "own", "value": 5, "effective": 5}
        r = api.put(f"/api/admin/users/{reader.id}/ai-limit", json={"mode": "none"})
        assert r.json()["ai_limit"] == {
            "mode": "none",
            "value": None,
            "effective": None,
        }
        r = api.put(f"/api/admin/users/{reader.id}/ai-limit", json={"mode": "default"})
        assert r.json()["ai_limit"] == {
            "mode": "default",
            "value": None,
            "effective": 20,
        }
        r = api.put(f"/api/admin/users/{reader.id}/ai-limit", json={"mode": "own"})
        assert r.status_code == 422

        assert api.put("/api/admin/ai-limit", json={"limit": None}).json() == {
            "limit": None
        }

    @pytest.mark.parametrize(
        "method,path,body",
        [
            ("GET", "/api/admin/ai-limit", None),
            ("PUT", "/api/admin/ai-limit", {"limit": 1}),
            ("PUT", "/api/admin/users/1/ai-limit", {"mode": "none"}),
            ("GET", "/api/admin/users", None),
        ],
    )
    def test_others_get_403(self, client, db_session, reader, method, path, body):
        r = sign_in_as(client, reader).request(method, path, json=body)
        assert r.status_code == 403
        db_session.expire_all()
        assert ai_usage.get_default_limit(db_session) is None
        assert all(u.ai_daily_limit is None for u in db_session.query(User))


def test_status_shows_own_usage(client, db_session, clock, make_user):
    alice = make_user("alice", limit=3)
    db_session.add(AIUsage(user_id=alice.id, day=DAY_1.date(), articles=3, tokens=50))
    db_session.commit()

    usage = sign_in_as(client, alice).get("/api/status").json()["ai_usage"]

    assert usage == {
        "articles_today": 3,
        "tokens_today": 50,
        "daily_limit": 3,
        "limit_reached": True,
        "resets_at": "2026-12-29T00:00:00Z",
    }


class TestManualActions:
    @pytest.fixture
    def alice(self, make_user):
        return make_user("alice", limit=2)

    @pytest.fixture
    def api(self, db_session, alice):
        app = FastAPI()
        app.state.limiter = actions.limiter
        actions.limiter.enabled = False
        app.include_router(actions.router, prefix="/api/actions")
        app.dependency_overrides[get_db] = lambda: db_session
        yield sign_in_as(TestClient(app, raise_server_exceptions=False), alice)
        actions.limiter.enabled = True

    @pytest.fixture(autouse=True)
    def mock_llm_client(self):
        with patch("app.services.llm_processor.create_chat_client"):
            yield

    def use_up(self, db_session, user):
        db_session.add(AIUsage(user_id=user.id, day=DAY_1.date(), articles=2))
        db_session.commit()

    def test_process_articles_reports_the_limit(
        self, api, db_session, clock, alice, add_articles
    ):
        add_articles(alice, 3)
        self.use_up(db_session, alice)

        r = api.post("/api/actions/process-articles")

        body = r.json()
        assert body["processed_count"] == 0
        assert body["limit_reached"] is True
        assert "daily AI limit is reached" in body["message"]
        assert len(waiting(db_session, alice)) == 3

    def test_process_articles_up_to_the_limit(
        self, api, db_session, clock, alice, add_articles
    ):
        add_articles(alice, 3)

        async def rate(self, article, prompt, categories):
            return {"summary": "Summary"}

        with (
            patch.object(LLMProcessor, "_analyze_article_comprehensive", rate),
            patch.object(LLMProcessor, "_detect_duplicates", AsyncMock()),
        ):
            body = api.post("/api/actions/process-articles").json()

        assert body["processed_count"] == 2
        assert body["limit_reached"] is True
        assert "daily AI limit was reached" in body["message"]

    def test_reprocess_keeps_the_rating_at_the_limit(
        self, api, db_session, clock, alice, add_articles
    ):
        (article_id,) = add_articles(alice, 1)
        article = db_session.get(Article, article_id)
        article.summary = "Rated before"
        db_session.commit()
        self.use_up(db_session, alice)

        r = api.post(f"/api/actions/reprocess-article/{article_id}")

        assert r.json()["limit_reached"] is True
        assert r.json()["processed"] is False
        db_session.expire_all()
        assert db_session.get(Article, article_id).summary == "Rated before"

    def test_regenerate_keeps_summaries_at_the_limit(
        self, api, db_session, clock, alice, add_articles
    ):
        (article_id,) = add_articles(alice, 1)
        db_session.get(Article, article_id).summary = "Rated before"
        db_session.commit()
        self.use_up(db_session, alice)

        r = api.post("/api/actions/regenerate-summaries")

        assert r.json()["limit_reached"] is True
        db_session.expire_all()
        assert db_session.get(Article, article_id).summary == "Rated before"
