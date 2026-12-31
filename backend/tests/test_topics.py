"""Tests for topics: sources that are a news search (GDELT, SearXNG)."""

import asyncio
import itertools
import json
from datetime import timedelta

import httpx
import pytest

from app.core.clock import utcnow
from app.models.article import Article
from app.models.feed import Feed
from app.models.user import User, UserState
from app.services import feed_repair, topic_search
from app.services.rss_fetcher import RSSFetcher
from tests.discovery_web import web_fixture  # noqa: F401


class FakeService:
    """A search service answering GDELT- or SearXNG-style JSON."""

    def __init__(self, monkeypatch):
        self.requests: list[httpx.Request] = []
        self.status = 200
        self.body: bytes = b""
        self.headers: dict[str, str] = {}
        # Answers given before the standing one: (status, body, headers)
        self.first: list[tuple[int, bytes, dict]] = []
        monkeypatch.setattr(topic_search, "search_client", self.client)

    def gdelt(self, articles: list[dict]) -> None:
        self.body = json.dumps({"articles": articles}).encode()

    def searxng(self, results: list[dict]) -> None:
        self.body = json.dumps({"results": results}).encode()

    def busy_first(self, times: int = 1, retry_after: str | None = None) -> None:
        """Answer "search less often" (as GDELT does) before the results."""
        headers = {"Retry-After": retry_after} if retry_after else {}
        self.first += [(429, GDELT_BUSY, headers)] * times

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.first:
            status, body, headers = self.first.pop(0)
            return httpx.Response(status, content=body, headers=headers)
        return httpx.Response(self.status, content=self.body, headers=self.headers)

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self.handler))


GDELT_BUSY = b"Please limit requests to one every 5 seconds or contact us."


@pytest.fixture
def service(monkeypatch):
    return FakeService(monkeypatch)


@pytest.fixture
def no_image_downloads(monkeypatch):
    async def keep_original(self, url, client):
        return None

    monkeypatch.setattr(RSSFetcher, "_download_image", keep_original)


def gdelt_article(n: int, title: str | None = None, **extra) -> dict:
    seen = utcnow() - timedelta(minutes=n)
    return {
        "url": f"https://www.news{n}.example/story-{n}?utm_source=gdelt#top",
        "title": title or f"Climbers reach summit number {n} in record time",
        "seendate": seen.strftime("%Y%m%dT%H%M%SZ"),
        "socialimage": f"https://img.news{n}.example/{n}.jpg",
        "domain": f"news{n}.example",
        "language": "English",
        **extra,
    }


def add_topic(db, user, words="climbing", **fields) -> Feed:
    topic = topic_search.make_topic(words, **fields)
    feed = Feed(
        user_id=user.id,
        url=topic.key,
        source_type="topic",
        title=topic.words,
        topic_words=topic.words,
        topic_language=topic.language,
        topic_region=topic.region,
        topic_site=topic.site,
    )
    db.add(feed)
    db.commit()
    return feed


def articles_of(db, feed) -> list[Article]:
    return db.query(Article).filter(Article.feed_id == feed.id).all()


# --- The services -----------------------------------------------------------


async def test_gdelt_items_carry_publisher_link_and_name(service):
    service.gdelt([gdelt_article(1), {"title": "No address"}])
    topic = topic_search.make_topic("climbing", "de", "lu", "https://www.Reuters.com/")

    items = await topic_search.search(topic, service=topic_search.GdeltSearch())

    [item] = items
    assert item.link == "https://www.news1.example/story-1"
    assert item.publisher == "news1.example"
    assert item.image == "https://img.news1.example/1.jpg"
    query = service.requests[0].url.params["query"]
    assert query == (
        "climbing sourcelang:german sourcecountry:luxembourg domain:reuters.com"
    )
    assert service.requests[0].url.host == "api.gdeltproject.org"


async def test_gdelt_refusal_in_plain_text_is_a_short_reason(service):
    service.body = b"The specified phrase is too short."
    with pytest.raises(topic_search.SearchRefusedError, match="did not accept") as e:
        await topic_search.search(
            topic_search.make_topic("ab"), service=topic_search.GdeltSearch()
        )
    assert "three letters" in e.value.advice
    service.status = 429
    with pytest.raises(topic_search.SearchBusyError, match="less often"):
        await topic_search.search(
            topic_search.make_topic("ab"), service=topic_search.GdeltSearch()
        )


async def test_gdelt_html_or_broken_json_is_not_blamed_on_the_words(service, caplog):
    service.body = b"<html><body>Internal error</body></html>"
    service.headers = {"content-type": "text/html"}
    with pytest.raises(topic_search.TopicSearchError) as e:
        await topic_search.search(
            topic_search.make_topic("climbing"), service=topic_search.GdeltSearch()
        )
    assert e.value.kind == "failed"
    # The log has the status and the start of the answer, not the words
    assert "HTTP 200" in caplog.text and "Internal error" in caplog.text
    assert "climbing" not in caplog.text

    # A stray backslash in a headline does not lose the whole answer
    service.headers = {}
    service.body = (
        b'{"articles": [{"url": "https://a.example/1", "title": "Up \\x and \\q",'
        b' "seendate": "20261231T100000Z"}]}'
    )
    [item] = await topic_search.search(
        topic_search.make_topic("climbing"), service=topic_search.GdeltSearch()
    )
    assert item.link == "https://a.example/1"


# --- Waiting when the service is busy ----------------------------------------


async def test_busy_answer_is_tried_again_after_a_rest(service, search_clock):
    service.gdelt([gdelt_article(1)])
    service.busy_first()
    gdelt = topic_search.GdeltSearch()

    [item] = await topic_search.search(
        topic_search.make_topic("climbing"), service=gdelt
    )

    assert item.link == "https://www.news1.example/story-1"
    assert len(service.requests) == 2
    assert sum(search_clock.waits) >= topic_search.BUSY_STEP


async def test_busy_answer_honours_retry_after(service, search_clock):
    service.gdelt([gdelt_article(1)])
    service.busy_first(retry_after="30")

    await topic_search.search(
        topic_search.make_topic("climbing"), service=topic_search.GdeltSearch()
    )

    assert len(service.requests) == 2
    assert sum(search_clock.waits) >= 30


async def test_rest_grows_after_each_busy_answer_and_gives_up(service, search_clock):
    service.status = 429
    service.body = GDELT_BUSY
    gdelt = topic_search.GdeltSearch()

    with pytest.raises(topic_search.SearchBusyError):
        await topic_search.search(topic_search.make_topic("climbing"), service=gdelt)

    assert len(service.requests) == topic_search.MAX_ATTEMPTS
    assert search_clock.waits == [
        topic_search.BUSY_STEP,
        2 * topic_search.BUSY_STEP,
    ]
    # The next search, too, waits for the rest; it does not go straight away
    assert gdelt.pacing.retry_in() >= 3 * topic_search.BUSY_STEP
    service.status = 200
    service.gdelt([])
    search_clock.waits.clear()
    await topic_search.search(topic_search.make_topic("climbing"), service=gdelt)
    assert sum(search_clock.waits) >= 3 * topic_search.BUSY_STEP
    # A success ends the rests
    assert gdelt.pacing.retry_in() <= gdelt.interval


async def test_search_that_cannot_wait_long_enough_gives_up(service, search_clock):
    service.status = 429
    service.body = GDELT_BUSY
    service.headers = {"Retry-After": "300"}
    gdelt = topic_search.GdeltSearch()

    with pytest.raises(topic_search.SearchBusyError):
        await topic_search.search(
            topic_search.make_topic("climbing"),
            service=gdelt,
            wait=topic_search.PREVIEW_WAIT,
        )

    # One request; the rest of 300 seconds is not waited
    assert len(service.requests) == 1
    assert sum(search_clock.waits) < topic_search.PREVIEW_WAIT


async def test_searxng_busy_is_handled_the_same_way(service, search_clock):
    service.searxng([{"url": "https://wort.lu/a", "title": "Politik heute"}])
    service.first = [(429, b"Too Many Requests", {"Retry-After": "12"})]

    [item] = await topic_search.search(
        topic_search.make_topic("Politik"),
        service=topic_search.SearxngSearch("https://search.example"),
    )

    assert item.link == "https://wort.lu/a"
    assert sum(search_clock.waits) >= 12


async def test_searxng_translates_the_same_topic(service):
    service.searxng(
        [
            {
                "url": "https://www.wort.lu/politik/a-1?fbclid=x&id=7",
                "title": "Regierung stellt Plan vor",
                "publishedDate": "2026-12-28T08:00:00+01:00",
                "img_src": "https://www.wort.lu/a.jpg",
            }
        ]
    )
    topic = topic_search.make_topic("Politik", "de", "lu", "wort.lu")
    [item] = await topic_search.search(
        topic, service=topic_search.SearxngSearch("https://search.example/")
    )
    assert item.link == "https://www.wort.lu/politik/a-1?id=7"
    assert item.publisher == "wort.lu"
    assert item.published_date.hour == 7
    params = service.requests[0].url.params
    assert params["q"] == "Politik site:wort.lu"
    assert params["language"] == "de-LU"
    assert params["format"] == "json"
    assert str(service.requests[0].url).startswith("https://search.example/search")


async def test_searxng_without_json_output_says_so(service):
    service.status = 403
    with pytest.raises(topic_search.TopicSearchError, match="json"):
        await topic_search.search(
            topic_search.make_topic("climbing"),
            service=topic_search.SearxngSearch("https://search.example"),
        )


def test_service_is_chosen_in_the_environment(monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "TOPIC_SEARCH_SERVICE", "")
    monkeypatch.setattr(settings, "SEARXNG_URL", "")
    assert isinstance(topic_search.search_service(), topic_search.GdeltSearch)
    monkeypatch.setattr(settings, "SEARXNG_URL", "http://searxng:8080")
    assert isinstance(topic_search.search_service(), topic_search.SearxngSearch)
    monkeypatch.setattr(settings, "TOPIC_SEARCH_SERVICE", "gdelt")
    assert isinstance(topic_search.search_service(), topic_search.GdeltSearch)
    monkeypatch.setattr(settings, "TOPIC_SEARCH_SERVICE", "off")
    assert topic_search.search_service() is None


async def test_searches_are_spaced_out(search_clock):
    pacing = topic_search._Pacing(6.0)
    starts = []

    async def one():
        await pacing.wait()
        starts.append(search_clock())
        await asyncio.sleep(0)
        pacing.done()

    await asyncio.gather(one(), one(), one())

    assert len(starts) == 3
    assert all(b - a >= 6.0 for a, b in itertools.pairwise(starts))


async def test_spacing_holds_across_event_loops(search_clock):
    """A preview (the app's event loop) and a run in another loop share it."""
    pacing = topic_search._Pacing(6.0)
    await pacing.wait()
    pacing.done()
    first = search_clock()

    def in_another_loop():
        async def other():
            await pacing.wait()
            pacing.done()
            return search_clock()

        return asyncio.run(other())

    second = await asyncio.to_thread(in_another_loop)
    assert second - first >= 6.0


def test_topic_key_is_independent_of_the_service_and_of_spelling():
    a = topic_search.make_topic("  Luxembourg   politics ", "de", "LU", "www.wort.lu")
    b = topic_search.make_topic("luxembourg politics", "de", "lu", "wort.lu")
    assert a.key == b.key
    assert a.words == "Luxembourg politics"
    with pytest.raises(topic_search.InvalidTopicError):
        topic_search.make_topic("x")
    with pytest.raises(topic_search.InvalidTopicError):
        topic_search.make_topic("climbing", site="not a site")


def test_near_identical_headlines():
    index = topic_search.HeadlineIndex(
        ["Climbers reach the summit of K2 in winter - Reuters"]
    )
    assert index.contains_similar("Climbers reach the summit of K2 in winter")
    assert index.contains_similar("climbers reach summit of K2 in winter!")
    assert not index.contains_similar("Climbers give up on K2 in winter")


# --- Fetching topics --------------------------------------------------------


async def test_topic_brings_articles_from_several_sites(
    db_session, test_user, service, web, no_image_downloads
):
    service.gdelt([gdelt_article(1), gdelt_article(2)])
    web.serve(
        "www.news1.example",
        "/story-1",
        '<html><head><meta property="og:site_name" content="News One">'
        '<meta property="og:description" content="What happened."></head>'
        "<body><p>Text</p></body></html>",
    )
    topic = add_topic(db_session, test_user)

    result = await RSSFetcher(db_session).fetch_single_feed(topic)

    assert result.new_articles == 2
    stored = {a.link: a for a in articles_of(db_session, topic)}
    one = stored["https://www.news1.example/story-1"]
    assert one.publisher == "News One"
    assert one.source_name == "News One"
    assert one.feed_source_title == "News One"
    assert one.description == "What happened."
    two = stored["https://www.news2.example/story-2"]
    assert two.publisher == "news2.example"
    assert topic.last_error is None and topic.last_fetched is not None
    # The publisher's page was read, politely: robots.txt first
    assert "www.news1.example/robots.txt" in web.fetched


async def test_items_without_publisher_address_are_dropped(
    db_session, test_user, service, no_image_downloads
):
    service.gdelt([gdelt_article(1), {"title": "Nowhere", "url": "javascript:x"}])
    topic = add_topic(db_session, test_user)
    await RSSFetcher(db_session).fetch_single_feed(topic)
    assert [a.title for a in articles_of(db_session, topic)] == [
        gdelt_article(1)["title"]
    ]


async def test_drops_articles_the_reader_has_by_address_and_headline(
    db_session, test_user, test_feed, service, no_image_downloads
):
    db_session.add_all(
        [
            # Same address with tracking parameters
            Article(
                user_id=test_user.id,
                feed_id=test_feed.id,
                title="Something else",
                link="https://www.news1.example/story-1?utm_medium=rss",
            ),
            # Almost the same headline, two days ago
            Article(
                user_id=test_user.id,
                feed_id=test_feed.id,
                title="Climbers reach summit number 2 in record time - Daily",
                link="https://elsewhere.example/a",
                created_at=utcnow() - timedelta(days=2),
            ),
            # The same headline long ago does not count
            Article(
                user_id=test_user.id,
                feed_id=test_feed.id,
                title="Climbers reach summit number 3 in record time",
                link="https://elsewhere.example/b",
                created_at=utcnow() - timedelta(days=5),
            ),
        ]
    )
    db_session.commit()
    service.gdelt(
        [
            gdelt_article(1),
            gdelt_article(2),
            gdelt_article(3),
            gdelt_article(4),
            # The same story from another site, in this run
            gdelt_article(5, title="Climbers reach summit number 4 in record time!"),
        ]
    )
    topic = add_topic(db_session, test_user)

    result = await RSSFetcher(db_session).fetch_single_feed(topic)

    assert result.new_articles == 2
    assert sorted(a.link for a in articles_of(db_session, topic)) == [
        "https://www.news3.example/story-3",
        "https://www.news4.example/story-4",
    ]


async def test_daily_cap_and_its_override(
    db_session, test_user, service, no_image_downloads, monkeypatch
):
    from app.core.config import settings

    service.gdelt(
        [
            gdelt_article(n, title=f"Headline {n} about unrelated thing {n}")
            for n in range(1, 31)
        ]
    )
    topic = add_topic(db_session, test_user)

    assert (await RSSFetcher(db_session).fetch_single_feed(topic)).new_articles == 20
    links = {a.link for a in articles_of(db_session, topic)}
    # Newest first
    assert "https://www.news1.example/story-1" in links
    assert "https://www.news21.example/story-21" not in links

    # The same day: nothing more
    assert (await RSSFetcher(db_session).fetch_single_feed(topic)).new_articles == 0

    monkeypatch.setattr(settings, "TOPIC_DAILY_ARTICLES", 25)
    assert (await RSSFetcher(db_session).fetch_single_feed(topic)).new_articles == 5


async def test_same_topic_of_several_readers_is_searched_once(
    db_session, test_user, service, no_image_downloads
):
    other = User(
        sub="other", email="other@example.com", name="Other", state=UserState.ACTIVE
    )
    db_session.add(other)
    db_session.commit()
    service.gdelt([gdelt_article(1)])
    mine = add_topic(db_session, test_user, "Climbing")
    theirs = add_topic(db_session, other, "climbing")
    elsewhere = add_topic(db_session, other, "climbing", language="de")

    await RSSFetcher(db_session).fetch_all_feeds()

    assert len(service.requests) == 2
    assert len(articles_of(db_session, mine)) == 1
    # The other reader's two topics found the same article: they get it once
    assert (
        len(articles_of(db_session, theirs) + articles_of(db_session, elsewhere)) == 1
    )


async def test_failing_service_marks_only_the_topic(
    db_session, test_user, test_feed, no_image_downloads, monkeypatch
):
    # The default fake service answers 503
    topic = add_topic(db_session, test_user)
    fetcher = RSSFetcher(db_session)

    async def feed_ok(url, days_back=None, client=None):
        from app.services.rss_fetcher import FeedDownload

        return FeedDownload(None, [], "Feed", None, [])

    monkeypatch.setattr(fetcher, "_download_feed", feed_ok)
    await fetcher.fetch_all_feeds()

    db_session.refresh(topic)
    db_session.refresh(test_feed)
    assert topic.last_error == "the search service answered HTTP 503"
    assert topic.failing_since is not None
    assert test_feed.last_error is None


async def test_busy_service_does_not_mark_the_topic_as_broken(
    db_session, test_user, service, no_image_downloads, authenticated_client
):
    service.status = 429
    service.body = GDELT_BUSY
    topic = add_topic(db_session, test_user)

    result = await RSSFetcher(db_session).fetch_single_feed(topic)

    db_session.refresh(topic)
    assert result.new_articles == 0
    assert topic.last_error == topic_search.BUSY
    assert topic.failing_since is None
    assert topic.last_fetched is None
    [listed] = [
        f for f in authenticated_client.get("/api/feeds").json() if f["id"] == topic.id
    ]
    assert listed["search_busy"] is True
    assert listed["failing_since"] is None

    # At the next run the topic brings its articles, up to the daily number
    service.status = 200
    service.gdelt(
        [
            gdelt_article(n, title=f"Headline {n} about unrelated thing {n}")
            for n in range(1, 31)
        ]
    )
    result = await RSSFetcher(db_session).fetch_single_feed(topic)
    db_session.refresh(topic)
    assert result.new_articles == 20
    assert topic.last_error is None and topic.last_fetched is not None


async def test_busy_answer_in_a_run_is_tried_again_in_the_same_run(
    db_session, test_user, service, no_image_downloads, search_clock
):
    service.gdelt([gdelt_article(1)])
    service.busy_first()
    topic = add_topic(db_session, test_user)

    await RSSFetcher(db_session).fetch_all_feeds()

    db_session.refresh(topic)
    assert len(service.requests) == 2
    assert topic.last_error is None
    assert len(articles_of(db_session, topic)) == 1


async def test_previews_and_runs_share_the_spacing(
    db_session,
    test_user,
    service,
    no_image_downloads,
    search_clock,
    authenticated_client,
):
    service.gdelt([gdelt_article(1)])
    add_topic(db_session, test_user, words="climbing")
    authenticated_client.post("/api/feeds/topic-preview", json={"words": "sailing"})
    after_preview = search_clock()

    await RSSFetcher(db_session).fetch_all_feeds()

    assert len(service.requests) == 2
    assert search_clock() - after_preview >= topic_search.GdeltSearch.interval


async def test_switching_the_service_keeps_stored_topics(
    db_session, test_user, service, no_image_downloads, monkeypatch
):
    from app.core.config import settings

    topic = add_topic(db_session, test_user, "Politik", language="de", region="lu")
    before = (topic.url, topic.topic_words, topic.topic_language, topic.topic_region)

    monkeypatch.setattr(settings, "SEARXNG_URL", "https://search.example")
    service.searxng(
        [{"url": "https://www.wort.lu/a", "title": "Regierung stellt Plan vor"}]
    )
    assert (await RSSFetcher(db_session).fetch_single_feed(topic)).new_articles == 1
    assert service.requests[0].url.host == "search.example"
    after = (topic.url, topic.topic_words, topic.topic_language, topic.topic_region)
    assert after == before


async def test_article_moves_to_a_normal_feed_that_brings_it(
    db_session, test_user, test_feed, service, no_image_downloads, monkeypatch
):
    service.gdelt([gdelt_article(1)])
    topic = add_topic(db_session, test_user)
    await RSSFetcher(db_session).fetch_single_feed(topic)
    [article] = articles_of(db_session, topic)
    article.relevance_score = 0.8
    article.llm_summary = "Rated"
    db_session.commit()

    fetcher = RSSFetcher(db_session)

    async def feed_brings_it(url, days_back=None, client=None):
        from app.services.rss_fetcher import FeedDownload

        entry = {
            "title": "Climbers reach summit number 1 in record time",
            "link": "https://www.news1.example/story-1?utm_source=rss",
            "description": "",
            "content": "",
            "author": "",
            "published_date": utcnow(),
            "extracted_images": [],
        }
        return FeedDownload(None, [], "Feed", None, [entry])

    monkeypatch.setattr(fetcher, "_download_feed", feed_brings_it)
    result = await fetcher.fetch_single_feed(test_feed)

    assert result.new_articles == 0
    db_session.refresh(article)
    assert article.feed_id == test_feed.id
    assert article.publisher is None
    assert article.relevance_score == 0.8 and article.llm_summary == "Rated"
    assert article.link == "https://www.news1.example/story-1?utm_source=rss"
    assert db_session.query(Article).count() == 1

    # Later runs know it as the feed's
    fetcher = RSSFetcher(db_session)
    monkeypatch.setattr(fetcher, "_download_feed", feed_brings_it)
    assert (await fetcher.fetch_single_feed(test_feed)).new_articles == 0


async def test_repair_skips_topics(db_session, test_user, monkeypatch):
    topic = add_topic(db_session, test_user)
    topic.failing_since = utcnow() - timedelta(days=3)
    db_session.commit()

    async def no_search(*args, **kwargs):
        raise AssertionError("a topic has no site to search")

    monkeypatch.setattr(feed_repair, "discover_sources", no_search)
    assert await feed_repair.repair_failing_feeds(db_session) == 0


# --- The API ----------------------------------------------------------------


def test_add_edit_and_delete_a_topic(authenticated_client, db_session, test_user):
    response = authenticated_client.post(
        "/api/feeds/",
        json={
            "source_type": "topic",
            "topic_words": "climbing",
            "topic_language": "en",
            "topic_site": "https://www.ukclimbing.com/news",
        },
    )
    assert response.status_code == 200, response.text
    feed = response.json()
    assert feed["source_type"] == "topic"
    assert feed["title"] == "climbing"
    assert feed["topic_site"] == "ukclimbing.com"
    assert feed["url"].startswith("topic:")

    again = authenticated_client.post(
        "/api/feeds/",
        json={
            "source_type": "topic",
            "topic_words": "Climbing",
            "topic_language": "en",
            "topic_site": "ukclimbing.com",
        },
    )
    assert again.status_code == 400

    edited = authenticated_client.put(
        f"/api/feeds/{feed['id']}",
        json={"topic_words": "bouldering", "topic_region": "gb", "url": "http://x"},
    ).json()
    assert edited["topic_words"] == "bouldering"
    assert edited["title"] == "bouldering"
    assert edited["topic_region"] == "gb"
    assert edited["topic_site"] == "ukclimbing.com"
    assert edited["url"] != feed["url"] and edited["url"].startswith("topic:")

    off = authenticated_client.put(
        f"/api/feeds/{feed['id']}", json={"is_active": False}
    ).json()
    assert off["is_active"] is False

    assert (
        authenticated_client.post(f"/api/feeds/{feed['id']}/rediscover").status_code
        == 400
    )
    assert authenticated_client.delete(f"/api/feeds/{feed['id']}").status_code == 200


def test_invalid_topic_is_refused(authenticated_client):
    response = authenticated_client.post(
        "/api/feeds/", json={"source_type": "topic", "topic_words": " "}
    )
    assert response.status_code == 400


def test_topic_options_name_the_service(authenticated_client, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "TOPIC_SEARCH_SERVICE", "")
    monkeypatch.setattr(settings, "SEARXNG_URL", "")
    options = authenticated_client.get("/api/feeds/topic-options").json()
    assert options["service"]["name"] == "GDELT"
    assert options["daily_articles"] == 20
    assert {"code": "de", "name": "German"} in options["languages"]
    assert {"code": "lu", "name": "Luxembourg"} in options["regions"]

    monkeypatch.setattr(settings, "TOPIC_SEARCH_SERVICE", "off")
    assert (
        authenticated_client.get("/api/feeds/topic-options").json()["service"] is None
    )


def test_topic_preview(authenticated_client, service):
    service.gdelt([gdelt_article(1), gdelt_article(2)])
    response = authenticated_client.post(
        "/api/feeds/topic-preview", json={"words": "climbing", "language": "en"}
    )
    body = response.json()
    assert body["status"] == "found"
    assert [a["publisher"] for a in body["articles"]] == [
        "news1.example",
        "news2.example",
    ]
    assert body["articles"][0]["link"] == "https://www.news1.example/story-1"

    service.status = 503
    failed = authenticated_client.post(
        "/api/feeds/topic-preview", json={"words": "climbing"}
    ).json()
    assert failed["status"] == "failed"
    assert "HTTP 503" in failed["message"]
    assert "still follow" in failed["message"]


def test_preview_waits_while_busy_then_shows_headlines(authenticated_client, service):
    service.gdelt([gdelt_article(1)])
    service.busy_first(retry_after="20")

    body = authenticated_client.post(
        "/api/feeds/topic-preview", json={"words": "climbing"}
    ).json()

    assert body["status"] == "found"
    assert len(service.requests) == 2


def test_preview_that_gives_up_says_why(authenticated_client, service, search_clock):
    service.status = 429
    service.body = GDELT_BUSY
    busy = authenticated_client.post(
        "/api/feeds/topic-preview", json={"words": "climbing"}
    ).json()
    assert busy["status"] == "busy"
    assert "GDELT is busy" in busy["message"]
    assert "still follow" in busy["message"]
    # It gave up within the time a reader waits
    assert sum(search_clock.waits) <= topic_search.PREVIEW_WAIT

    service.status = 200
    service.body = b"Your search contained a keyword that was too short."
    refused = authenticated_client.post(
        "/api/feeds/topic-preview", json={"words": "EU vote"}
    ).json()
    assert refused["status"] == "refused"
    assert "did not accept the search words" in refused["message"]
    assert "three letters" in refused["message"]
    assert "still follow" not in refused["message"]


def test_preview_when_the_service_cannot_be_reached(authenticated_client, monkeypatch):
    def unreachable(request):
        raise httpx.ConnectError("no route", request=request)

    monkeypatch.setattr(
        topic_search,
        "search_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(unreachable)),
    )
    body = authenticated_client.post(
        "/api/feeds/topic-preview", json={"words": "battery"}
    ).json()
    assert body["status"] == "unreachable"
    assert "GDELT cannot be reached" in body["message"]
    assert "still follow" in body["message"]


def test_feed_list_says_when_a_new_topic_is_searched(
    authenticated_client, db_session, test_user, monkeypatch
):
    from datetime import datetime

    from app.services.scheduler import scheduler

    at = datetime(2027, 1, 1, 12, 0)
    monkeypatch.setattr(scheduler, "next_fetch_at", lambda: at)
    topic = add_topic(db_session, test_user)

    [listed] = [
        f for f in authenticated_client.get("/api/feeds").json() if f["id"] == topic.id
    ]
    assert listed["search_busy"] is False
    assert listed["last_fetched"] is None
    assert listed["next_search_at"].startswith("2027-01-01T12:00")


def test_migrations_have_one_head():
    from pathlib import Path

    from alembic.config import Config
    from alembic.script import ScriptDirectory

    config = Config(str(Path(__file__).parents[1] / "alembic.ini"))
    config.set_main_option(
        "script_location", str(Path(__file__).parents[1] / "alembic")
    )
    assert len(ScriptDirectory.from_config(config).get_heads()) == 1
