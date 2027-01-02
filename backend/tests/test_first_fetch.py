"""New sources are fetched and rated right after they are added."""

import asyncio
import json
from unittest.mock import AsyncMock, Mock

import pytest
from sqlalchemy.orm import sessionmaker

from app.core.clock import utcnow
from app.models.article import Article
from app.models.feed import NEWSLETTER, Feed
from app.models.user import User
from app.services import llm_processor, newspaper_generator, rss_fetcher
from app.services.first_fetch import FirstFetches, first_fetches, update_guard
from app.services.rate_limiter import TokenBucketRateLimiter
from app.services.rss_fetcher import FeedFetchResult


@pytest.fixture
def api(authenticated_client, monkeypatch):
    from app.api.endpoints import feeds

    monkeypatch.setattr(feeds.limiter, "enabled", False)
    return authenticated_client


def add_feed(db, user, url, **fields) -> Feed:
    feed = Feed(user_id=user.id, url=url, **{"source_type": "rss", **fields})
    db.add(feed)
    db.commit()
    return feed


def make_user(db, name) -> User:
    user = User(email=f"{name}@example.com", sub=f"sub-{name}", name=name)
    db.add(user)
    db.commit()
    return user


# --- Adding queues the new sources ------------------------------------------


class TestAddingQueues:
    def test_a_feed_added_by_hand(self, api, test_user, first_fetch_runs):
        created = api.post(
            "/api/feeds/",
            json={"url": "https://news.example/feed", "title": "News Example"},
        ).json()
        assert first_fetch_runs == [{created["id"]}]
        assert created["title"] == "News Example"

    def test_a_news_sitemap(self, api, first_fetch_runs):
        created = api.post(
            "/api/feeds/",
            json={
                "url": "https://news.example/sitemap.xml",
                "source_type": "news_sitemap",
            },
        ).json()
        assert first_fetch_runs == [{created["id"]}]

    def test_a_topic(self, api, first_fetch_runs):
        created = api.post(
            "/api/feeds/", json={"source_type": "topic", "topic_words": "climbing"}
        ).json()
        assert first_fetch_runs == [{created["id"]}]

    def test_a_personal_address(self, api, first_fetch_runs):
        created = api.post(
            "/api/feeds/",
            json={
                "url": "https://paper.example/feed?token=s3cret",
                "is_personal": True,
                "source_title": "Paper",
            },
        ).json()
        assert first_fetch_runs == [{created["id"]}]
        # The typed name stands until the feed gives its own
        assert created["title"] == "Paper"

    def test_a_feed_list_is_one_run(self, api, db_session, test_user, first_fetch_runs):
        add_feed(db_session, test_user, "https://old.example/f")
        response = api.post(
            "/api/feeds/opml/import",
            json={
                "sources": [
                    {"url": "https://a.example/f", "name": "A"},
                    {"url": "https://b.example/f", "name": "B"},
                    {"url": "https://old.example/f", "name": "Old"},
                ]
            },
        )
        assert response.json()["added"] == 2
        new_ids = {
            f.id
            for f in db_session.query(Feed).filter(Feed.url != "https://old.example/f")
        }
        assert first_fetch_runs == [new_ids]

    def test_a_refused_source_starts_nothing(self, api, test_feed, first_fetch_runs):
        response = api.post("/api/feeds/", json={"url": test_feed.url})
        assert response.status_code == 400
        assert first_fetch_runs == []

    def test_typed_name_without_found_name(self, api):
        created = api.post(
            "/api/feeds/",
            json={"url": "https://n.example/feed", "source_title": "Typed"},
        ).json()
        assert created["title"] == "Typed"

    def test_no_name_known(self, api):
        created = api.post("/api/feeds/", json={"url": "https://n.example/f2"}).json()
        assert created["title"] is None


def test_newsletters_are_never_queued(db_session, test_user):
    letter = add_feed(db_session, test_user, "mail:x", source_type=NEWSLETTER)
    queue = FirstFetches()
    assert queue.add([letter]) == []
    assert not queue.busy_for(test_user.id)


# --- The status and the feed list tell -------------------------------------


def test_status_tells_each_reader(db_session, test_user, authenticated_client):
    assert (
        authenticated_client.get("/api/status").json()["fetching_new_sources"] is False
    )

    other = make_user(db_session, "other")
    first_fetches.add([add_feed(db_session, other, "https://o.example/f")])
    assert (
        authenticated_client.get("/api/status").json()["fetching_new_sources"] is False
    )

    mine = add_feed(db_session, test_user, "https://m.example/f")
    first_fetches.add([mine])
    assert (
        authenticated_client.get("/api/status").json()["fetching_new_sources"] is True
    )
    [listed] = [
        f for f in authenticated_client.get("/api/feeds").json() if f["id"] == mine.id
    ]
    assert listed["fetching_now"] is True


# --- The worker ---------------------------------------------------------------


@pytest.fixture
def queue(db_engine):
    return FirstFetches(sessionmaker(bind=db_engine, autoflush=False))


@pytest.fixture
def steps(monkeypatch):
    """Fetching, rating and the newspaper, recorded instead of done."""
    calls = {"fetched": [], "rated": [], "papers": []}

    async def fetch_feeds(self, feeds, days_back=None):
        calls["fetched"].append({f.id for f in feeds})
        for feed in feeds:
            feed.last_fetched = utcnow()
        self.db.commit()
        return [FeedFetchResult(new_articles=1) for _ in feeds]

    async def rate(self, article_ids=None, user_id=None):
        calls["rated"].append(user_id)
        return 0

    async def paper(self, user_id, target_date=None):
        calls["papers"].append(user_id)

    monkeypatch.setattr(rss_fetcher.RSSFetcher, "fetch_feeds", fetch_feeds)
    monkeypatch.setattr(llm_processor.LLMProcessor, "process_articles", rate)
    monkeypatch.setattr(
        newspaper_generator.NewspaperGenerator, "generate_newspaper_for_user", paper
    )
    return calls


class TestWorker:
    async def test_fetches_only_the_new_sources_then_rates(
        self, queue, steps, db_session, test_user
    ):
        add_feed(db_session, test_user, "https://known.example/f")
        new = add_feed(db_session, test_user, "https://new.example/f")
        queue.add([new])
        assert queue.busy_for(test_user.id)

        await queue.run()

        assert steps == {
            "fetched": [{new.id}],
            "rated": [test_user.id],
            "papers": [test_user.id],
        }
        assert not queue.busy_for(test_user.id)

    async def test_sources_added_during_a_run_come_next(
        self, queue, steps, db_session, test_user, monkeypatch
    ):
        first = add_feed(db_session, test_user, "https://1.example/f")
        second = add_feed(db_session, test_user, "https://2.example/f")
        third = add_feed(db_session, test_user, "https://3.example/f")
        fetch = rss_fetcher.RSSFetcher.fetch_feeds

        async def fetch_and_add_more(self, feeds, days_back=None):
            if not steps["fetched"]:
                queue.add([second])
                queue.add([third])
                await queue.run()  # A second request: the running worker takes them
            return await fetch(self, feeds, days_back)

        monkeypatch.setattr(rss_fetcher.RSSFetcher, "fetch_feeds", fetch_and_add_more)
        queue.add([first])
        await queue.run()

        assert steps["fetched"] == [{first.id}, {second.id, third.id}]
        assert not queue.busy_for(test_user.id)

    async def test_waits_for_the_regular_update(
        self, queue, steps, db_session, test_user
    ):
        new = add_feed(db_session, test_user, "https://new.example/f")
        guard = update_guard()
        await guard.acquire()
        queue.add([new])
        run = asyncio.create_task(queue.run())
        await asyncio.sleep(0.01)
        assert steps["fetched"] == []
        assert queue.busy_for(test_user.id)

        # The regular update fetched it meanwhile: it is not fetched again
        new.last_fetched = utcnow()
        db_session.commit()
        guard.release()
        await run

        assert steps["fetched"] == []
        assert steps["rated"] == [test_user.id]

    async def test_the_regular_update_waits_for_a_first_fetch(
        self, queue, db_session, test_user, monkeypatch
    ):
        from app.services.scheduler import FeedScheduler

        order = []
        release = asyncio.Event()

        async def slow_batch(batch):
            order.append("first fetch")
            await release.wait()
            order.append("first fetch done")

        async def regular(self):
            order.append("regular update")

        monkeypatch.setattr(queue, "_run_batch", slow_batch)
        monkeypatch.setattr(FeedScheduler, "_fetch_and_process", regular)
        queue.add([add_feed(db_session, test_user, "https://new.example/f")])
        run = asyncio.create_task(queue.run())
        await asyncio.sleep(0.01)
        update = asyncio.create_task(FeedScheduler().fetch_and_process())
        await asyncio.sleep(0.01)
        release.set()
        await asyncio.gather(run, update)

        assert order == ["first fetch", "first fetch done", "regular update"]

    async def test_a_failing_run_ends_the_state(
        self, queue, db_session, test_user, monkeypatch
    ):
        async def broken(self, feeds, days_back=None):
            raise RuntimeError("site down")

        monkeypatch.setattr(rss_fetcher.RSSFetcher, "fetch_feeds", broken)
        queue.add([add_feed(db_session, test_user, "https://down.example/f")])
        await queue.run()
        assert not queue.busy_for(test_user.id)

    async def test_deactivated_readers_and_inactive_sources_are_skipped(
        self, queue, steps, db_session, test_user
    ):
        paused = add_feed(db_session, test_user, "https://p.example/f", is_active=False)
        assert queue.add([paused]) == []


class TestRealRating:
    """The rating itself runs as in every rating run."""

    @pytest.fixture(autouse=True)
    def no_token_limit(self, monkeypatch):
        monkeypatch.setattr(
            llm_processor, "_shared_rate_limiter", TokenBucketRateLimiter(10_000_000)
        )

    @pytest.fixture
    def ai_calls(self, monkeypatch):
        """A stand-in AI; nothing is fetched and no newspaper is built."""
        real = llm_processor.LLMProcessor
        calls = []

        async def create(**kwargs):
            calls.append(kwargs)
            return Mock(
                choices=[
                    Mock(message=Mock(content=json.dumps({"summary": "Summary"})))
                ],
                usage=None,
            )

        def make(db):
            processor = real(db)
            processor.client.chat.completions.create = create
            processor.duplicate_detector.process_article_for_duplicates = AsyncMock(
                return_value=None
            )
            return processor

        monkeypatch.setattr(llm_processor, "LLMProcessor", make)
        monkeypatch.setattr(
            llm_processor, "_shared_rate_limiter", TokenBucketRateLimiter(10_000_000)
        )
        monkeypatch.setattr(
            rss_fetcher.RSSFetcher, "fetch_feeds", AsyncMock(return_value=[])
        )
        monkeypatch.setattr(
            newspaper_generator.NewspaperGenerator,
            "generate_newspaper_for_user",
            AsyncMock(),
        )
        return calls

    def articles(self, db, user, feed, count):
        db.add_all(
            Article(
                user_id=user.id,
                feed_id=feed.id,
                title=f"Article {i}",
                link=f"https://new.example/{i}",
                description="Text",
            )
            for i in range(count)
        )
        db.commit()

    async def test_daily_limit_holds(self, queue, ai_calls, db_session, test_user):
        test_user.ai_daily_limit = 2
        db_session.commit()
        feed = add_feed(db_session, test_user, "https://new.example/f")
        self.articles(db_session, test_user, feed, 5)

        queue.add([feed])
        await queue.run()

        assert len(ai_calls) == 2
        db_session.expire_all()
        waiting = db_session.query(Article).filter(Article.summary.is_(None)).count()
        assert waiting == 3

    async def test_two_runs_at_once_rate_each_article_once(
        self, queue, ai_calls, db_session, test_user
    ):
        feed = add_feed(db_session, test_user, "https://new.example/f")
        self.articles(db_session, test_user, feed, 4)
        other_queue = FirstFetches(queue._session_factory)
        queue.add([feed])
        other_queue.add([feed])

        await asyncio.gather(queue.run(), other_queue.run())

        assert len(ai_calls) == 4
