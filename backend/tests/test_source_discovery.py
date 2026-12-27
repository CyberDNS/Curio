"""Tests for finding a site's sources (feeds, news sitemaps) from its address."""

import gzip

import pytest

from app.core.config import settings
from app.services import source_discovery
from app.services.news_sitemap import SitemapParseError, parse_sitemap_bytes
from app.services.robots import parse_robots
from app.services.source_discovery import discover_sources, normalise_address
from tests.discovery_web import fixture, web_fixture  # noqa: F401


def daily_site(web):
    web.serve_fixture("daily.example", "/", "home_with_feed.html")
    web.serve_fixture("daily.example", "/news.rss", "news.rss")


def gazette_site(web):
    web.serve_fixture("gazette.example", "/", "home_without_feed.html")
    web.serve_fixture("gazette.example", "/robots.txt", "robots_news.txt")
    web.serve_fixture("gazette.example", "/sitemaps/fr/news.xml", "news_fr.xml")
    web.serve_fixture("gazette.example", "/sitemaps/de/news.xml", "news_de.xml")


async def test_feed_named_in_the_page(web):
    daily_site(web)

    result = await discover_sources("daily.example")

    assert result.status == "found"
    [offer] = result.offers
    assert offer.kind == "rss"
    assert offer.url == "https://daily.example/news.rss"
    assert offer.title == "Example Daily – Schlagzeilen"
    assert offer.article_count == 3
    # Newest first
    assert [a.title for a in offer.latest] == [
        "Dritte Meldung des Tages",
        "Erste Meldung des Tages",
        "Zweite Meldung des Tages",
    ]
    # A feed was named, so the usual addresses are not tried
    assert "daily.example/feed" not in web.fetched
    assert web.requests[0].headers["user-agent"].startswith("Curio/")


async def test_a_feed_address_is_one_offer(web):
    daily_site(web)
    web.serve_fixture("daily.example", "/robots.txt", "robots_news.txt")

    result = await discover_sources("https://daily.example/news.rss")

    assert [o.url for o in result.offers] == ["https://daily.example/news.rss"]
    assert not any("sitemaps" in url for url in web.fetched)


async def test_usual_feed_address_when_the_page_names_none(web):
    web.serve_fixture("daily.example", "/", "home_without_feed.html")
    web.serve_fixture("daily.example", "/rss.xml", "news.rss")

    result = await discover_sources("daily.example")

    assert [o.url for o in result.offers] == ["https://daily.example/rss.xml"]


async def test_news_sitemaps_from_robots_txt(web):
    gazette_site(web)

    result = await discover_sources("gazette.example")

    assert result.status == "found"
    assert [(o.kind, o.url, o.title) for o in result.offers] == [
        (
            "news_sitemap",
            "https://gazette.example/sitemaps/fr/news.xml",
            "Example Gazette (fr)",
        ),
        (
            "news_sitemap",
            "https://gazette.example/sitemaps/de/news.xml",
            "Example Gazette (de)",
        ),
    ]
    fr = result.offers[0]
    assert fr.article_count == 3
    assert fr.latest[0].title == "Article un"
    assert fr.latest[-1].title == "Article ancien"
    # The ordinary sitemaps are not read when the site lists news sitemaps
    assert not any("articles.xml" in url or "navigation" in url for url in web.fetched)


async def test_sitemap_index_follows_its_news_child(web):
    web.serve_fixture("daily.example", "/", "home_without_feed.html")
    web.serve(
        "daily.example",
        "/robots.txt",
        "User-agent: *\nDisallow: /Sso\n\nSitemap: https://daily.example/Sitemap_Index.xml.gz\n",
        "text/plain",
    )
    web.serve_fixture(
        "daily.example", "/Sitemap_Index.xml.gz", "sitemap_index.xml", gzipped=True
    )
    web.serve_fixture(
        "daily.example", "/Sitemap_Current.xml.gz", "sitemap_ordinary.xml", gzipped=True
    )
    web.serve_fixture(
        "daily.example", "/Sitemap_News.xml.gz", "news_fr.xml", gzipped=True
    )

    result = await discover_sources("daily.example")

    assert [(o.kind, o.url) for o in result.offers] == [
        ("news_sitemap", "https://daily.example/Sitemap_News.xml.gz")
    ]
    assert "daily.example/Sitemap_Current.xml.gz" not in web.fetched
    assert not any("Archiv" in url for url in web.fetched)


async def test_index_without_news_children_reads_only_a_few(web):
    web.serve_fixture("daily.example", "/", "home_without_feed.html")
    web.serve(
        "daily.example",
        "/robots.txt",
        "Sitemap: https://daily.example/Sitemap_Index.xml.gz\n",
        "text/plain",
    )
    index = fixture("sitemap_index.xml").replace(b"Sitemap_News", b"Sitemap_Tags")
    web.serve("daily.example", "/Sitemap_Index.xml.gz", gzip.compress(index))
    web.serve_fixture(
        "daily.example", "/Sitemap_Current.xml.gz", "sitemap_ordinary.xml", gzipped=True
    )

    result = await discover_sources("daily.example")

    assert result.status == "nothing_found"
    children = [u for u in web.fetched if "Sitemap_" in u and "Index" not in u]
    # The newest few, never the old archive
    assert children == [
        "daily.example/Sitemap_Current.xml.gz",
        "daily.example/Sitemap_Nav.xml.gz",
        "daily.example/Sitemap_Tags.xml.gz",
    ]


async def test_empty_news_sitemap_and_ordinary_sitemap_are_not_offered(web):
    web.serve_fixture("gazette.example", "/", "home_without_feed.html")
    web.serve(
        "gazette.example",
        "/robots.txt",
        "Sitemap: https://gazette.example/news.xml\n"
        "Sitemap: https://gazette.example/news-pages.xml\n",
        "text/plain",
    )
    web.serve_fixture("gazette.example", "/news.xml", "news_empty.xml")
    web.serve_fixture("gazette.example", "/news-pages.xml", "sitemap_ordinary.xml")

    result = await discover_sources("gazette.example")

    assert result.status == "nothing_found"
    assert result.offers == []
    assert "gazette.example/news-pages.xml" in web.fetched


async def test_nothing_found_says_what_to_do(web):
    web.serve_fixture("plain.example", "/", "home_without_feed.html")

    result = await discover_sources("plain.example")

    assert result.status == "nothing_found"
    assert "No feed or news list was found" in result.message
    assert "enter a feed address directly" in result.message


async def test_unreachable_site(web):
    result = await discover_sources("nowhere.example")

    assert result.status == "unreachable"
    assert result.message.startswith("The site could not be reached")


async def test_typed_host_is_tried_with_www(web):
    web.serve_fixture("www.daily.example", "/", "home_with_feed.html")
    web.serve_fixture("www.daily.example", "/news.rss", "news.rss")

    result = await discover_sources("daily.example")

    assert [o.url for o in result.offers] == ["https://www.daily.example/news.rss"]


async def test_http_only_site_typed_without_scheme(web):
    web.serve_fixture("village.example", "/", "home_with_feed.html")
    web.serve_fixture("village.example", "/news.rss", "news.rss")
    web.http_only.add("village.example")

    result = await discover_sources("village.example")

    assert result.status == "found"
    assert [o.url for o in result.offers] == ["http://village.example/news.rss"]
    # The https attempt came first and went through the same checks
    assert web.requests[0].url.scheme == "https"


async def test_typed_https_is_not_downgraded(web):
    web.serve_fixture("village.example", "/", "home_with_feed.html")
    web.http_only.add("village.example")

    result = await discover_sources("https://village.example/")

    assert result.status == "unreachable"
    assert all(r.url.scheme == "https" for r in web.requests)


async def test_unknown_host_is_not_tried_again_with_http(web, monkeypatch):
    from app.services import safe_fetch

    looked_up = []
    resolve = safe_fetch.resolve_host

    async def counting(host, port):
        looked_up.append(host)
        return await resolve(host, port)

    monkeypatch.setattr(safe_fetch, "resolve_host", counting)

    result = await discover_sources("nowhere.example")

    assert result.status == "unreachable"
    # https and www. tried once each; http only for hosts that resolve
    assert looked_up == ["nowhere.example", "www.nowhere.example"]


async def test_site_that_refuses_readers(web):
    web.serve("closed.example", "/", "Forbidden", status=403)

    result = await discover_sources("closed.example")

    assert result.status == "refused"


async def test_robots_txt_is_respected(web):
    daily_site(web)
    web.serve(
        "daily.example", "/robots.txt", "User-agent: *\nDisallow: /\n", "text/plain"
    )

    result = await discover_sources("daily.example")

    assert result.status == "robots"
    assert web.fetched == ["daily.example/robots.txt"]


async def test_robots_txt_of_curio_overrides_the_general_rules(web):
    daily_site(web)
    web.serve(
        "daily.example",
        "/robots.txt",
        "User-agent: *\nDisallow: /\n\nUser-agent: Curio\nAllow: /\n",
        "text/plain",
    )

    result = await discover_sources("daily.example")

    assert result.status == "found"


async def test_internal_address_is_refused(web):
    web.host("intranet.example", "10.0.0.5")
    daily_site(web)
    web.redirect("daily.example", "/", "http://127.0.0.1/")

    assert (await discover_sources("intranet.example")).status == "blocked"
    assert (await discover_sources("daily.example")).status == "blocked"
    assert all(not url.startswith(("intranet", "127.")) for url in web.fetched)


async def test_operator_allows_an_internal_host(web, monkeypatch):
    monkeypatch.setattr(settings, "ALLOWED_INTERNAL_HOSTS", "intranet.example")
    web.serve_fixture("intranet.example", "/", "home_with_feed.html")
    web.serve_fixture("intranet.example", "/news.rss", "news.rss")
    web.host("intranet.example", "10.0.0.5")

    result = await discover_sources("http://intranet.example/")

    assert result.status == "found"
    assert result.offers[0].url == "http://intranet.example/news.rss"


async def test_page_limit(web, monkeypatch):
    monkeypatch.setattr(source_discovery, "MAX_REQUESTS", 4)
    gazette_site(web)

    result = await discover_sources("gazette.example")

    assert len(web.requests) == 4
    assert result.status == "nothing_found"


def test_normalise_address():
    assert normalise_address("example.org") == "https://example.org/"
    assert normalise_address(" https://example.org/feed ") == "https://example.org/feed"
    assert normalise_address("ftp://example.org") is None
    assert normalise_address("not an address") is None
    assert normalise_address("") is None


def test_robots_rules_with_wildcards():
    robots = parse_robots(fixture("robots_news.txt").decode(), "curio")

    assert robots.rules.allows("https://gazette.example/fr/story/a-1")
    assert not robots.rules.allows("https://gazette.example/data/x.json")
    assert not robots.rules.allows("https://gazette.example/fr/search")
    assert robots.rules.allows("https://gazette.example/fr/search/more")
    assert len(robots.sitemaps) == 6

    gpt = parse_robots(fixture("robots_news.txt").decode(), "gptbot")
    assert not gpt.rules.allows("https://gazette.example/fr/story/a-1")


def test_sitemap_with_entity_declarations_is_refused():
    attack = (
        b'<?xml version="1.0"?><!DOCTYPE lolz [<!ENTITY lol "lol">'
        b'<!ENTITY lol2 "&lol;&lol;&lol;">]>'
        b'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        b"<url><loc>&lol2;</loc></url></urlset>"
    )
    with pytest.raises(SitemapParseError):
        parse_sitemap_bytes(attack)


def test_ordinary_sitemap_stops_early():
    urls = b"".join(
        b"<url><loc>https://daily.example/page-%d.html</loc></url>" % i
        for i in range(5000)
    )
    sitemap = parse_sitemap_bytes(
        b'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        + urls
        + b"</urlset>"
    )
    assert sitemap.url_count == 100
    assert not sitemap.is_news
