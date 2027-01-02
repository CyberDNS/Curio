"""The feed list as an OPML file: importing one from another RSS reader
(preview, then only what the reader confirms) and exporting one's own feeds."""

from unittest.mock import patch

import pytest
from lxml import etree

from app.core.auth import create_access_token
from app.core.config import settings
from app.models.category import Category
from app.models.feed import Feed
from app.models.user import User
from app.services import ai_usage, feed_list

INTERNAL = "192.168.1.20"


def opml(*outlines: str, head: str = "") -> bytes:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n<opml version="2.0">'
        f"<head><title>Subscriptions</title>{head}</head>"
        f"<body>{''.join(outlines)}</body></opml>"
    ).encode()


def feed(url: str, text: str = "", title: str = "") -> str:
    attributes = f'type="rss" xmlUrl="{url}"'
    if text:
        attributes += f' text="{text}"'
    if title:
        attributes += f' title="{title}"'
    return f"<outline {attributes}/>"


@pytest.fixture
def api(authenticated_client, monkeypatch):
    from app.api.endpoints import feeds

    monkeypatch.setattr(feeds.limiter, "enabled", False)
    return authenticated_client


def preview(api, data: bytes):
    return api.post(
        "/api/feeds/opml/preview",
        content=data,
        headers={"Content-Type": "application/xml"},
    )


def by_url(body) -> dict[str, dict]:
    return {source["url"]: source for source in body["sources"]}


def feeds_of(db_session, user) -> list[Feed]:
    return db_session.query(Feed).filter(Feed.user_id == user.id).all()


def make_user(db_session, name: str) -> User:
    user = User(email=f"{name}@example.com", sub=f"sub-{name}", name=name)
    db_session.add(user)
    db_session.commit()
    return user


class TestReading:
    def test_folders_are_read_through(self):
        data = opml(
            '<outline text="Tech">'
            + feed("https://a.example/feed", text="A")
            + '<outline text="Deeper">'
            + feed("https://b.example/feed", title="B")
            + "</outline></outline>",
            feed("https://c.example/feed"),
        )
        sources = feed_list.read_feed_list(data)
        assert [(s.url, s.name) for s in sources] == [
            ("https://a.example/feed", "A"),
            ("https://b.example/feed", "B"),
            ("https://c.example/feed", "c.example"),
        ]

    def test_title_wins_over_text(self):
        data = opml(feed("https://a.example/f", text="short", title="Long name"))
        assert feed_list.read_feed_list(data)[0].name == "Long name"

    def test_attribute_case_does_not_matter(self):
        data = opml('<outline text="A" xmlurl="https://a.example/f"/>')
        assert feed_list.read_feed_list(data)[0].url == "https://a.example/f"

    @pytest.mark.parametrize(
        "data",
        [
            b"<opml><body><outline xmlUrl='https://a.example/f'>",
            b"not xml at all",
            b"",
        ],
    )
    def test_broken_files_are_refused(self, data):
        with pytest.raises(feed_list.FeedListError):
            feed_list.read_feed_list(data)

    def test_other_xml_is_refused(self):
        with pytest.raises(feed_list.FeedListError, match="not an OPML"):
            feed_list.read_feed_list(b"<rss><channel/></rss>")

    def test_a_file_without_feeds_is_refused(self):
        with pytest.raises(feed_list.FeedListError, match="no feeds"):
            feed_list.read_feed_list(opml('<outline text="Empty folder"/>'))

    def test_billion_laughs_is_refused(self):
        data = b"""<?xml version="1.0"?>
<!DOCTYPE lolz [<!ENTITY lol "lol"><!ENTITY lol2 "&lol;&lol;&lol;&lol;">]>
<opml><body><outline text="&lol2;" xmlUrl="https://a.example/f"/></body></opml>"""
        with pytest.raises(feed_list.FeedListError, match="DOCTYPE"):
            feed_list.read_feed_list(data)

    def test_external_entity_is_refused(self):
        data = b"""<?xml version="1.0"?>
<!DOCTYPE opml [<!ENTITY secret SYSTEM "file:///etc/passwd">]>
<opml><body><outline text="&secret;" xmlUrl="https://a.example/f"/></body></opml>"""
        with pytest.raises(feed_list.FeedListError, match="DOCTYPE"):
            feed_list.read_feed_list(data)

    def test_doctype_in_another_encoding_is_refused(self):
        data = """<?xml version="1.0" encoding="UTF-16"?>
<!DOCTYPE opml [<!ENTITY x "y">]>
<opml><body><outline text="&x;" xmlUrl="https://a.example/f"/></body></opml>""".encode(
            "utf-16"
        )
        with pytest.raises(feed_list.FeedListError):
            feed_list.read_feed_list(data)

    def test_too_big_is_refused(self):
        data = opml(feed("https://a.example/f")) + b" " * feed_list.MAX_FILE_BYTES
        with pytest.raises(feed_list.FeedListError, match="larger than"):
            feed_list.read_feed_list(data)

    def test_too_many_sources_are_refused(self):
        data = opml(
            *(feed(f"https://a.example/{i}") for i in range(feed_list.MAX_SOURCES + 1))
        )
        with pytest.raises(feed_list.FeedListError, match="more than"):
            feed_list.read_feed_list(data)


class TestPreview:
    def test_shows_every_source_with_what_becomes_of_it(
        self, api, db_session, test_user, fake_dns
    ):
        fake_dns.update(
            {
                "new.example": ["93.184.216.34"],
                "have.example": ["93.184.216.34"],
                "rsshub.home": [INTERNAL],
            }
        )
        db_session.add(Feed(user_id=test_user.id, url="https://have.example/feed"))
        db_session.commit()
        data = opml(
            feed("https://new.example/feed", text="New"),
            feed("https://have.example/feed", text="Have"),
            feed("https://rsshub.home/feed", text="Hub"),
            feed("ftp://new.example/feed", text="Ftp"),
            feed("https://new.example/feed", text="New again"),
        )

        response = preview(api, data)

        assert response.status_code == 200
        sources = response.json()["sources"]
        assert [(s["name"], s["status"]) for s in sources] == [
            ("New", "new"),
            ("Have", "already_added"),
            ("Hub", "unusable"),
            ("Ftp", "unusable"),
            ("New again", "unusable"),
        ]
        assert "ALLOWED_INTERNAL_HOSTS" in sources[2]["reason"]
        assert "web address" in sources[3]["reason"]
        assert "twice" in sources[4]["reason"]

    def test_adds_nothing(self, api, db_session, test_user):
        preview(api, opml(feed("https://new.example/feed")))
        assert feeds_of(db_session, test_user) == []

    def test_allowed_internal_host_is_usable(self, api, fake_dns, monkeypatch):
        monkeypatch.setattr(settings, "ALLOWED_INTERNAL_HOSTS", "rsshub.home")
        fake_dns["rsshub.home"] = [INTERNAL]
        body = preview(api, opml(feed("https://rsshub.home/feed"))).json()
        assert body["sources"][0]["status"] == "new"

    def test_a_host_that_does_not_resolve_is_usable(self, api, fake_dns):
        body = preview(api, opml(feed("https://gone.example/feed"))).json()
        assert body["sources"][0]["status"] == "new"

    def test_another_readers_feeds_do_not_count(self, api, db_session):
        other = make_user(db_session, "other")
        db_session.add(Feed(user_id=other.id, url="https://new.example/feed"))
        db_session.commit()
        body = preview(api, opml(feed("https://new.example/feed"))).json()
        assert body["sources"][0]["status"] == "new"

    def test_tells_the_daily_limit(self, api, db_session):
        assert (
            preview(api, opml(feed("https://a.example/f"))).json()["daily_limit"]
            is None
        )
        ai_usage.set_default_limit(db_session, 50)
        assert (
            preview(api, opml(feed("https://a.example/f"))).json()["daily_limit"] == 50
        )

    def test_refusal_is_a_clear_message(self, api):
        response = preview(api, b"<opml><body>")
        assert response.status_code == 400
        assert "broken" in response.json()["detail"]

    def test_a_huge_body_is_refused(self, api):
        response = preview(api, b" " * (feed_list.MAX_FILE_BYTES + 1))
        assert response.status_code == 413

    def test_needs_a_signed_in_reader(self, client):
        assert preview(client, opml(feed("https://a.example/f"))).status_code == 401


class TestImport:
    def chosen(self, api, *sources):
        return api.post(
            "/api/feeds/opml/import",
            json={"sources": [{"url": u, "name": n} for u, n in sources]},
        )

    def test_adds_what_the_reader_chose(self, api, db_session, test_user):
        response = self.chosen(
            api, ("https://a.example/f", "A"), ("https://b.example/f", "B")
        )
        assert response.json()["added"] == 2
        feeds = {f.url: f for f in feeds_of(db_session, test_user)}
        assert set(feeds) == {"https://a.example/f", "https://b.example/f"}
        assert feeds["https://a.example/f"].title == "A"
        assert feeds["https://a.example/f"].source_type == "rss"
        assert not feeds["https://a.example/f"].is_personal

    def test_checks_again_and_never_stops_at_a_bad_source(
        self, api, db_session, test_user, fake_dns
    ):
        fake_dns.update({"ok.example": ["93.184.216.34"], "rsshub.home": [INTERNAL]})
        db_session.add(Feed(user_id=test_user.id, url="https://ok.example/have"))
        db_session.commit()

        response = self.chosen(
            api,
            ("https://rsshub.home/feed", "Hub"),
            ("javascript:alert(1)", "Bad"),
            ("https://ok.example/have", "Have"),
            ("https://ok.example/new", "New"),
            ("https://ok.example/new", "New twice"),
        )

        body = response.json()
        assert body["added"] == 1
        assert [s["name"] for s in body["not_added"]] == [
            "Hub",
            "Bad",
            "Have",
            "New twice",
        ]
        urls = sorted(f.url for f in feeds_of(db_session, test_user))
        assert urls == ["https://ok.example/have", "https://ok.example/new"]

    def test_dead_source_is_added(self, api, db_session, test_user, fake_dns):
        # A host that does not resolve shows up as failing at its first fetch
        body = self.chosen(api, ("https://gone.example/feed", "Gone")).json()
        assert body["added"] == 1

    def test_subscribed_when_the_site_has_a_personal_address(
        self, api, db_session, test_user
    ):
        db_session.add(
            Feed(
                user_id=test_user.id,
                url="https://paper.example/feed?token=abc",
                is_personal=True,
                is_subscribed=True,
            )
        )
        db_session.commit()
        self.chosen(api, ("https://paper.example/world.rss", "World"))
        added = (
            db_session.query(Feed)
            .filter(Feed.url == "https://paper.example/world.rss")
            .one()
        )
        assert added.is_subscribed

    def test_starts_no_fetch_and_no_rating(self, api):
        with (
            patch("app.services.rss_fetcher.RSSFetcher.fetch_all_feeds") as fetch,
            patch("app.services.llm_processor.LLMProcessor.process_articles") as rate,
        ):
            self.chosen(api, ("https://a.example/f", "A"))
        fetch.assert_not_called()
        rate.assert_not_called()

    def test_no_categories_are_made(self, api, db_session):
        before = db_session.query(Category).count()
        self.chosen(api, ("https://a.example/f", "A"))
        assert db_session.query(Category).count() == before

    def test_too_many_at_once_are_refused(self, api, db_session, test_user):
        sources = [(f"https://a.example/{i}", "A") for i in range(1001)]
        assert self.chosen(api, *sources).status_code == 422
        assert feeds_of(db_session, test_user) == []


class TestExport:
    @pytest.fixture
    def sources(self, db_session, test_user):
        db_session.add_all(
            [
                Feed(
                    user_id=test_user.id,
                    url="https://a.example/feed?x=1&y=2",
                    title="Tom & Jerry <news>",
                ),
                Feed(
                    user_id=test_user.id,
                    url="https://b.example/feed",
                    title="B feed",
                    source_title="B",
                ),
                Feed(
                    user_id=test_user.id,
                    url="https://paper.example/feed?token=secret",
                    is_personal=True,
                ),
                Feed(
                    user_id=test_user.id,
                    url="mailto:letters@example.com",
                    source_type="newsletter",
                ),
                Feed(user_id=test_user.id, url="topic:x", source_type="topic"),
                Feed(
                    user_id=test_user.id,
                    url="https://c.example/news-sitemap.xml",
                    source_type="news_sitemap",
                ),
            ]
        )
        db_session.commit()

    def test_holds_only_feeds_other_readers_can_use(self, api, sources):
        response = api.get("/api/feeds/opml")
        assert response.status_code == 200
        assert "attachment" in response.headers["content-disposition"]
        assert b"secret" not in response.content
        outlines = etree.fromstring(response.content).findall(".//outline")
        assert [(o.get("xmlUrl"), o.get("text")) for o in outlines] == [
            ("https://a.example/feed?x=1&y=2", "Tom & Jerry <news>"),
            ("https://b.example/feed", "B"),
        ]

    def test_summary_counts_what_is_left_out(self, api, sources):
        assert api.get("/api/feeds/opml/summary").json() == {
            "exported": 2,
            "personal": 1,
            "newsletters": 1,
            "topics": 1,
            "news_sitemaps": 1,
        }

    def test_another_readers_feeds_are_never_exported(self, api, db_session):
        other = make_user(db_session, "other")
        db_session.add(Feed(user_id=other.id, url="https://other.example/feed"))
        db_session.commit()
        assert b"other.example" not in api.get("/api/feeds/opml").content
        assert api.get("/api/feeds/opml/summary").json()["exported"] == 0

    def test_round_trip_into_an_empty_curio(self, api, client, db_session, sources):
        exported = api.get("/api/feeds/opml").content

        newcomer = make_user(db_session, "newcomer")
        client.cookies.set("auth_token", create_access_token(data={"sub": newcomer.id}))
        listed = preview(client, exported).json()["sources"]
        assert all(s["status"] == "new" for s in listed)
        client.post(
            "/api/feeds/opml/import",
            json={"sources": [{"url": s["url"], "name": s["name"]} for s in listed]},
        )

        assert sorted(f.url for f in feeds_of(db_session, newcomer)) == [
            "https://a.example/feed?x=1&y=2",
            "https://b.example/feed",
        ]
        again = client.get("/api/feeds/opml").content
        urls = [o.get("xmlUrl") for o in etree.fromstring(again).findall(".//outline")]
        assert urls == ["https://a.example/feed?x=1&y=2", "https://b.example/feed"]


def test_feed_list_shows_more_than_a_hundred_feeds(api, db_session, test_user):
    db_session.add_all(
        Feed(user_id=test_user.id, url=f"https://a.example/{i}") for i in range(150)
    )
    db_session.commit()
    assert len(api.get("/api/feeds/").json()) == 150
