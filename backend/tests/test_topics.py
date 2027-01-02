"""Tests for topics: sources that are a news search (Bing News, SearXNG)."""

import asyncio
import itertools
import json
import logging
from datetime import timedelta
from email.utils import format_datetime
from urllib.parse import quote
from xml.sax.saxutils import escape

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
    """A search service answering as Bing News (RSS) or SearXNG (JSON)."""

    def __init__(self, monkeypatch):
        self.requests: list[httpx.Request] = []
        self.status = 200
        self.body: bytes = b""
        self.headers: dict[str, str] = {}
        monkeypatch.setattr(topic_search, "search_client", self.client)

    def bing(self, items: list[dict]) -> None:
        self.body = bing_rss(items)
        self.headers = {"content-type": "application/xml; charset=utf-8"}

    def searxng(self, results: list[dict]) -> None:
        self.body = json.dumps({"results": results}).encode()

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return httpx.Response(self.status, content=self.body, headers=self.headers)

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self.handler))


def bing_link(url: str | None) -> str:
    """Bing's redirecting link, with the article's address in `url`."""
    target = f"&url={quote(url, safe='')}" if url else ""
    return (
        "http://www.bing.com/news/apiclick.aspx?ref=FexRss&aid=&tid=0123abcd"
        f"{target}&c=1234567890&mkt=en-us"
    )


def bing_rss(items: list[dict]) -> bytes:
    """An answer of the same form as Bing News with format=rss."""
    ns = "https://www.bing.com/news/search?q=x&amp;format=rss"
    parts = []
    for item in items:
        fields = [f"<title>{escape(item['title'])}</title>"]
        if "link" in item:
            fields.append(f"<link>{escape(item['link'])}</link>")
        else:
            fields.append(f"<link>{escape(bing_link(item.get('url')))}</link>")
        fields.append(
            f"<description>{escape(item.get('description', ''))}</description>"
        )
        if item.get("date"):
            fields.append(
                f"<pubDate>{format_datetime(item['date'], usegmt=True)}</pubDate>"
            )
        if item.get("source"):
            fields.append(f"<News:Source>{escape(item['source'])}</News:Source>")
        fields.append(
            "<News:Image>http://www.bing.com/th?id=ONUT.abc&amp;pid=News</News:Image>"
            "<News:ImageSize>w={0}&amp;h={1}&amp;c=14</News:ImageSize>"
        )
        parts.append("<item>" + "".join(fields) + "</item>")
    return (
        '<?xml version="1.0" encoding="utf-8" ?>'
        f'<rss version="2.0" xmlns:News="{ns}"><channel>'
        "<title>x - BingNews</title><link>https://www.bing.com/news/search</link>"
        "<description>Search results</description>"
        "<copyright>Copyright Microsoft.</copyright>"
        + "".join(parts)
        + "</channel></rss>"
    ).encode()


@pytest.fixture
def service(monkeypatch):
    return FakeService(monkeypatch)


@pytest.fixture
def no_image_downloads(monkeypatch):
    async def keep_original(self, url, client):
        return None

    monkeypatch.setattr(RSSFetcher, "_download_image", keep_original)


def news_item(n: int, title: str | None = None, **extra) -> dict:
    """A Bing News result about climbing, n minutes old."""
    from datetime import UTC

    return {
        "url": f"https://www.news{n}.example/story-{n}?utm_source=bing#top",
        "title": title or f"Climbers reach summit number {n} in record time",
        "description": f"Climbing news {n}: the team reached the top at dawn ...",
        "date": (utcnow() - timedelta(minutes=n)).replace(tzinfo=UTC),
        "source": f"News {n}",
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


def result(title: str, summary: str = "", age: timedelta = timedelta(hours=1)):
    """A search result as every service gives it back."""
    return topic_search.TopicItem(
        title=title,
        link="https://news.example/a",
        publisher="News",
        published_date=utcnow() - age,
        summary=summary,
    )


def kept(words: str, *titles: str, language: str | None = None) -> list[str]:
    topic = topic_search.make_topic(words, language=language)
    items = [result(t) for t in titles]
    return [i.title for i in topic_search.relevant(topic, items)]


# --- Bing News --------------------------------------------------------------


async def test_bing_items_carry_the_publishers_own_link_name_and_text(service):
    service.bing(
        [
            news_item(1),
            # No article address in Bing's link: dropped
            news_item(2, url=None),
            # Bing's link points to Bing itself: dropped
            news_item(3, url="https://www.bing.com/news/other"),
        ]
    )
    topic = topic_search.make_topic("climbing", "de", "lu", "https://www.Reuters.com/")

    [item] = await topic_search.search(topic, service=topic_search.BingNewsSearch())

    assert item.link == "https://www.news1.example/story-1"
    assert item.publisher == "News 1"
    assert item.summary.startswith("Climbing news 1:")
    assert item.as_article()["description"] == item.summary
    # Bing's pictures are kept from programs by its robots.txt: the page gives one
    assert item.image is None
    assert item.published_date is not None and item.published_date.tzinfo is None
    request = service.requests[0]
    assert request.url.host == "www.bing.com"
    assert request.url.path == "/news/search"
    params = request.url.params
    assert params["q"] == "climbing site:reuters.com"
    assert params["format"] == "rss"
    assert params["setlang"] == "de"
    assert params["cc"] == "lu"
    assert params["mkt"] == "de-LU"
    assert params["qft"] == 'sortbydate="1"+interval="7"'
    assert "Curio" in request.headers["user-agent"]


async def test_bing_language_or_region_alone(service):
    service.bing([])
    bing = topic_search.BingNewsSearch()
    await topic_search.search(topic_search.make_topic("Tesla", "fr"), service=bing)
    await topic_search.search(
        topic_search.make_topic("Tesla", region="ch"), service=bing
    )
    first, second = (r.url.params for r in service.requests)
    assert first["setlang"] == "fr" and "cc" not in first and "mkt" not in first
    assert second["cc"] == "ch" and "setlang" not in second and "mkt" not in second


async def test_bing_results_are_newest_first_and_old_ones_never_come(service):
    from datetime import UTC

    now = utcnow().replace(tzinfo=UTC)
    service.bing(
        [
            news_item(1, date=now - timedelta(days=40)),
            news_item(2, date=now - timedelta(hours=1)),
            news_item(3, date=now - timedelta(days=8)),
            news_item(4, date=now - timedelta(minutes=5)),
        ]
    )
    items = await topic_search.search(
        topic_search.make_topic("climbing"), service=topic_search.BingNewsSearch()
    )
    assert [i.link for i in items] == [
        "https://www.news4.example/story-4",
        "https://www.news2.example/story-2",
    ]


async def test_bing_refusals_and_unreadable_answers_say_why(service, caplog):
    bing = topic_search.BingNewsSearch()
    topic = topic_search.make_topic("climbing")
    service.status = 429
    service.body = b"Too Many Requests"
    with pytest.raises(topic_search.TopicSearchError, match="HTTP 429") as e:
        await topic_search.search(topic, service=bing)
    assert e.value.kind == "failed"
    # Tried once only: the next update tries again
    assert len(service.requests) == 1

    service.status = 200
    service.body = b"<html><body>Please solve this puzzle</body></html>"
    with pytest.raises(topic_search.TopicSearchError, match="cannot read"):
        await topic_search.search(topic, service=bing)
    # The log has the status and the start of the answer, not the words
    assert "HTTP 200" in caplog.text and "puzzle" in caplog.text
    assert "climbing" not in caplog.text


async def test_bing_answer_with_entities_is_not_resolved(service):
    service.body = (
        b'<?xml version="1.0"?><!DOCTYPE rss [<!ENTITY x SYSTEM "file:///etc/passwd">]>'
        b"<rss><channel><item><title>climbing &x;</title>"
        b"<link>http://www.bing.com/news/apiclick.aspx?url=https%3a%2f%2fa.example%2f1"
        b"</link></item></channel></rss>"
    )
    items = await topic_search.search(
        topic_search.make_topic("climbing"), service=topic_search.BingNewsSearch()
    )
    assert [i.title for i in items] == ["climbing"]


# --- Only what is about the topic -------------------------------------------


def test_every_search_word_must_be_in_the_headline_or_text():
    assert kept(
        "Home Assistant",
        "Home Assistant 2027.1 brings a new energy dashboard",
        "Cowboys assistant coach leaves for a college job",
        "My home lab: why I moved my assistant to a Pi",
    ) == [
        "Home Assistant 2027.1 brings a new energy dashboard",
        "My home lab: why I moved my assistant to a Pi",
    ]
    assert kept(
        "heat pump",
        "Heat pump rebate and tax changes coming in 2027",
        "Drivers pay more at the pumps as the gas suspension ends",
    ) == ["Heat pump rebate and tax changes coming in 2027"]
    # The short text counts as well
    topic = topic_search.make_topic("heat pump")
    [item] = topic_search.relevant(
        topic,
        [
            result("Groceries top-up and rebates", "A new heat pump grant starts"),
            result("Groceries top-up and rebates", "Pumps at the petrol station"),
        ],
    )
    assert item.summary == "A new heat pump grant starts"


def test_a_word_counts_at_the_start_of_a_longer_one_whatever_case_and_accents():
    assert kept(
        "Elektroauto",
        "Norwegen: 39.921 neue Elektroautos im Dezember",
        "Der größte ELEKTROAUTO-Test des Jahres",
        "Familienauto gesucht: der Polestar 4",
    ) == [
        "Norwegen: 39.921 neue Elektroautos im Dezember",
        "Der größte ELEKTROAUTO-Test des Jahres",
    ]
    assert kept(
        "intelligence artificielle",
        "L'Intelligence Artificielle à l'école",
        "Intelligénce artificiélle : ce qui change",
        "L'intelligence des abeilles",
    ) == [
        "L'Intelligence Artificielle à l'école",
        "Intelligénce artificiélle : ce qui change",
    ]
    assert kept("élan", "Elan vital", "Vital") == ["Elan vital"]
    # Only at the start of a word, never inside one
    assert kept("tram", "Tram lines at night", "Kilogram prices") == [
        "Tram lines at night"
    ]


def test_words_in_quotation_marks_count_as_one_phrase():
    assert kept(
        '"heat pump" Berlin',
        "Berlin: heat pump grants doubled",
        "Berlin pump stations feel the heat",
        "Heat-pump boom in Berlin",
    ) == ["Berlin: heat pump grants doubled", "Heat-pump boom in Berlin"]


def test_or_and_excluded_words():
    assert kept(
        "tram OR bus Luxembourg",
        "Luxembourg tram runs all night",
        "Luxembourg bus timetable changes",
        "Luxembourg train delays",
    ) == ["Luxembourg tram runs all night", "Luxembourg bus timetable changes"]
    assert kept("Tesla -Musk", "Tesla sales record", "Musk says Tesla ...") == [
        "Tesla sales record"
    ]


def test_results_plainly_in_another_script_are_dropped_when_a_language_is_chosen():
    assert kept(
        "Unraid",
        "TrueNAS or Unraid on an old PC?",
        "Karakeep 在 Unraid 上的完整部署指南：两种方案实战",
        language="en",
    ) == ["TrueNAS or Unraid on an old PC?"]
    # Without a language, every script is fine
    assert len(kept("Unraid", "Karakeep 在 Unraid 上的完整部署指南", "Unraid 8")) == 2
    # Latin names in a Greek headline do not make it foreign
    assert kept("Tesla", "Η Tesla σπάει ρεκόρ πωλήσεων", language="el") == [
        "Η Tesla σπάει ρεκόρ πωλήσεων"
    ]
    # Vietnamese is in Latin letters: it is the words that drop it here
    assert kept(
        "Luxembourg tram",
        "Nữ hacker 23 tuổi bị truy nã ở châu Âu",
        "Luxembourg tram runs all night",
        language="en",
    ) == ["Luxembourg tram runs all night"]


async def test_searxng_results_are_filtered_the_same_way(service):
    service.searxng(
        [
            {
                "url": "https://www.wort.lu/a",
                "title": "Politik: Regierung stellt Plan vor",
                "content": "Die Regierung ...",
            },
            {"url": "https://www.wort.lu/b", "title": "Fussball am Wochenende"},
        ]
    )

    items = await topic_search.search(
        topic_search.make_topic("Politik"),
        service=topic_search.SearxngSearch("https://search.example"),
    )
    assert [i.link for i in items] == ["https://www.wort.lu/a"]
    assert items[0].summary == "Die Regierung ..."


# --- SearXNG, the choice of service, and the pauses between searches --------


async def test_searxng_translates_the_same_topic(service):
    published = (utcnow() - timedelta(hours=3)).isoformat() + "+00:00"
    service.searxng(
        [
            {
                "url": "https://www.wort.lu/politik/a-1?fbclid=x&id=7",
                "title": "Politik: Regierung stellt Plan vor",
                "publishedDate": published,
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
    assert item.image == "https://www.wort.lu/a.jpg"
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


async def test_searxng_refusing_searches_is_a_failure_with_its_reason(service):
    service.status = 429
    with pytest.raises(topic_search.TopicSearchError, match="HTTP 429"):
        await topic_search.search(
            topic_search.make_topic("climbing"),
            service=topic_search.SearxngSearch("https://search.example"),
        )
    assert len(service.requests) == 1


def test_service_is_chosen_in_the_environment(monkeypatch, caplog):
    from app.core.config import settings

    monkeypatch.setattr(topic_search, "_retired_noted", set())
    monkeypatch.setattr(settings, "TOPIC_SEARCH_SERVICE", "")
    monkeypatch.setattr(settings, "SEARXNG_URL", "")
    assert isinstance(topic_search.search_service(), topic_search.BingNewsSearch)
    monkeypatch.setattr(settings, "TOPIC_SEARCH_SERVICE", "bing")
    assert isinstance(topic_search.search_service(), topic_search.BingNewsSearch)
    monkeypatch.setattr(settings, "TOPIC_SEARCH_SERVICE", "searxng")
    assert topic_search.search_service() is None
    monkeypatch.setattr(settings, "SEARXNG_URL", "http://searxng:8080")
    assert isinstance(topic_search.search_service(), topic_search.SearxngSearch)
    monkeypatch.setattr(settings, "TOPIC_SEARCH_SERVICE", "")
    assert isinstance(topic_search.search_service(), topic_search.SearxngSearch)
    monkeypatch.setattr(settings, "TOPIC_SEARCH_SERVICE", "off")
    assert topic_search.search_service() is None


def test_gdelt_setting_means_the_default_and_says_so_once(monkeypatch, caplog):
    from app.core.config import settings

    monkeypatch.setattr(topic_search, "_retired_noted", set())
    monkeypatch.setattr(settings, "TOPIC_SEARCH_SERVICE", "gdelt")
    monkeypatch.setattr(settings, "SEARXNG_URL", "")
    with caplog.at_level(logging.WARNING, logger=topic_search.__name__):
        for _ in range(3):
            assert isinstance(
                topic_search.search_service(), topic_search.BingNewsSearch
            )
    notes = [r for r in caplog.records if "gdelt" in r.getMessage().lower()]
    assert len(notes) == 1
    # With a SearXNG instance set, the default is that instance
    monkeypatch.setattr(settings, "SEARXNG_URL", "http://searxng:8080")
    assert isinstance(topic_search.search_service(), topic_search.SearxngSearch)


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


async def test_a_preview_that_cannot_have_its_turn_in_time_gives_up(search_clock):
    pacing = topic_search._Pacing(100.0)
    await pacing.wait()
    pacing.done()
    with pytest.raises(topic_search.TopicSearchError, match="under way"):
        await pacing.wait(deadline=search_clock() + 30)
    # A run waits as long as it takes
    await pacing.wait()
    pacing.done()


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
    service.bing([news_item(1), news_item(2)])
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
    # Without a page of its own, the name and short text Bing gave stay
    assert two.publisher == "News 2"
    assert two.description.startswith("Climbing news 2:")
    assert topic.last_error is None and topic.last_fetched is not None
    # The publisher's page was read, politely: robots.txt first
    assert "www.news1.example/robots.txt" in web.fetched


async def test_items_without_publisher_address_are_dropped(
    db_session, test_user, service, no_image_downloads
):
    service.bing([news_item(1), {"title": "Nowhere", "url": "javascript:x"}])
    topic = add_topic(db_session, test_user)
    await RSSFetcher(db_session).fetch_single_feed(topic)
    assert [a.title for a in articles_of(db_session, topic)] == [news_item(1)["title"]]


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
    service.bing(
        [
            news_item(1),
            news_item(2),
            news_item(3),
            news_item(4),
            # The same story from another site, in this run
            news_item(5, title="Climbers reach summit number 4 in record time!"),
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

    service.bing(
        [
            news_item(n, title=f"Headline {n} about unrelated thing {n}")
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
    service.bing([news_item(1)])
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


async def test_refused_search_shows_as_failing_with_its_reason_then_recovers(
    db_session, test_user, service, no_image_downloads, authenticated_client
):
    service.status = 429
    service.body = b"Too Many Requests"
    topic = add_topic(db_session, test_user)

    result = await RSSFetcher(db_session).fetch_single_feed(topic)

    db_session.refresh(topic)
    assert result.new_articles == 0
    assert "HTTP 429" in topic.last_error
    assert topic.failing_since is not None
    assert topic.last_fetched is None
    # Tried once: the next update tries again
    assert len(service.requests) == 1
    [listed] = [
        f for f in authenticated_client.get("/api/feeds").json() if f["id"] == topic.id
    ]
    assert "search_busy" not in listed
    assert listed["failing_since"] is not None
    assert "HTTP 429" in listed["last_error"]

    # At the next run the topic brings its articles, up to the daily number
    service.status = 200
    service.bing(
        [
            news_item(n, title=f"Headline {n} about unrelated thing {n}")
            for n in range(1, 31)
        ]
    )
    result = await RSSFetcher(db_session).fetch_single_feed(topic)
    db_session.refresh(topic)
    assert result.new_articles == 20
    assert topic.last_error is None and topic.last_fetched is not None
    assert topic.failing_since is None


async def test_old_busy_message_goes_with_the_first_search_that_works(
    db_session, test_user, service, no_image_downloads
):
    topic = add_topic(db_session, test_user)
    # As a topic was left by the search service that is gone
    topic.last_error = "the search service is busy and asks to search less often"
    topic.last_error_at = utcnow()
    db_session.commit()
    service.bing([news_item(1)])

    await RSSFetcher(db_session).fetch_all_feeds()

    db_session.refresh(topic)
    assert topic.last_error is None and topic.last_error_at is None
    assert topic.failing_since is None
    assert len(articles_of(db_session, topic)) == 1


async def test_only_recent_results_about_the_topic_are_stored(
    db_session, test_user, service, no_image_downloads
):
    from datetime import UTC

    service.bing(
        [
            news_item(1),
            news_item(
                2,
                title="Cowboys assistant coach leaves for a college job",
                description="The coach moves on.",
            ),
            news_item(3, date=utcnow().replace(tzinfo=UTC) - timedelta(days=40)),
        ]
    )
    topic = add_topic(db_session, test_user)

    # The first search after adding has no days_back: old results still stay out
    result = await RSSFetcher(db_session).fetch_single_feed(topic)

    assert result.new_articles == 1
    [article] = articles_of(db_session, topic)
    assert article.link == "https://www.news1.example/story-1"


async def test_previews_and_runs_share_the_spacing(
    db_session,
    test_user,
    service,
    no_image_downloads,
    search_clock,
    authenticated_client,
):
    service.bing([news_item(1)])
    add_topic(db_session, test_user, words="climbing")
    authenticated_client.post("/api/feeds/topic-preview", json={"words": "sailing"})
    after_preview = search_clock()

    await RSSFetcher(db_session).fetch_all_feeds()

    assert len(service.requests) == 2
    assert search_clock() - after_preview >= topic_search.BingNewsSearch.interval


async def test_switching_the_service_keeps_stored_topics(
    db_session, test_user, service, no_image_downloads, monkeypatch
):
    from app.core.config import settings

    topic = add_topic(db_session, test_user, "Politik", language="de", region="lu")
    before = (topic.url, topic.topic_words, topic.topic_language, topic.topic_region)

    monkeypatch.setattr(settings, "SEARXNG_URL", "https://search.example")
    service.searxng(
        [
            {
                "url": "https://www.wort.lu/a",
                "title": "Politik: Regierung stellt Plan vor",
            }
        ]
    )
    assert (await RSSFetcher(db_session).fetch_single_feed(topic)).new_articles == 1
    assert service.requests[0].url.host == "search.example"
    after = (topic.url, topic.topic_words, topic.topic_language, topic.topic_region)
    assert after == before


async def test_article_moves_to_a_normal_feed_that_brings_it(
    db_session, test_user, test_feed, service, no_image_downloads, monkeypatch
):
    service.bing([news_item(1)])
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
    assert options["service"] == {
        "name": "Bing News",
        "url": "https://www.bing.com/news",
        "provider": "Microsoft",
    }
    assert options["daily_articles"] == 20
    assert {"code": "de", "name": "German"} in options["languages"]
    assert {"code": "lu", "name": "Luxembourg"} in options["regions"]

    monkeypatch.setattr(settings, "TOPIC_SEARCH_SERVICE", "off")
    assert (
        authenticated_client.get("/api/feeds/topic-options").json()["service"] is None
    )


def test_topic_preview(authenticated_client, service):
    service.bing(
        [
            news_item(1),
            news_item(2, title="Assistant coach leaves", description="Football."),
            news_item(3, url=None),
        ]
    )
    response = authenticated_client.post(
        "/api/feeds/topic-preview", json={"words": "climbing", "language": "en"}
    )
    body = response.json()
    assert body["status"] == "found"
    assert body["message"] == "1 current article about the topic."
    assert [a["publisher"] for a in body["articles"]] == ["News 1"]
    assert body["articles"][0]["link"] == "https://www.news1.example/story-1"

    service.status = 503
    failed = authenticated_client.post(
        "/api/feeds/topic-preview", json={"words": "climbing"}
    ).json()
    assert failed["status"] == "failed"
    assert failed["message"].startswith("The search did not work: ")
    assert "HTTP 503" in failed["message"]
    assert "still follow" in failed["message"]

    service.status = 429
    refused = authenticated_client.post(
        "/api/feeds/topic-preview", json={"words": "climbing"}
    ).json()
    assert refused["status"] == "failed"
    assert "did not work" in refused["message"] and "HTTP 429" in refused["message"]
    assert "busy" not in refused["message"]


def test_preview_with_nothing_about_the_topic_advises_other_words(
    authenticated_client, service
):
    service.bing(
        [news_item(1, title="Petrol pumps", description="Prices at the pumps.")]
    )
    body = authenticated_client.post(
        "/api/feeds/topic-preview", json={"words": "heat pump"}
    ).json()
    assert body["status"] == "nothing_found"
    assert body["message"].startswith("Nothing found at the moment.")
    assert "fewer or other search words" in body["message"]
    assert body["articles"] == []


async def test_preview_shows_what_following_brings(
    db_session, test_user, service, no_image_downloads, authenticated_client
):
    from datetime import UTC

    service.bing(
        [
            news_item(1),
            news_item(2, title="Petrol pumps", description="Nothing about it"),
            news_item(3, date=utcnow().replace(tzinfo=UTC) - timedelta(days=30)),
            news_item(4),
        ]
    )
    preview = authenticated_client.post(
        "/api/feeds/topic-preview", json={"words": "climbing"}
    ).json()
    topic = add_topic(db_session, test_user)
    await RSSFetcher(db_session).fetch_single_feed(topic)

    shown = [a["link"] for a in preview["articles"]]
    stored = [a.link for a in articles_of(db_session, topic)]
    assert sorted(shown) == sorted(stored)
    assert len(shown) == 2


def test_preview_waits_its_turn_behind_other_searches(
    authenticated_client, service, search_clock
):
    service.bing([news_item(1)])
    # Another search just started; the preview waits the pause, then searches
    bing = topic_search.search_service()
    bing.pacing._last = search_clock()

    body = authenticated_client.post(
        "/api/feeds/topic-preview", json={"words": "climbing"}
    ).json()

    assert body["status"] == "found"
    assert sum(search_clock.waits) >= bing.interval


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
    assert body["message"].startswith(
        "The search did not work: Bing News cannot be reached."
    )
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
    assert "search_busy" not in listed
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
