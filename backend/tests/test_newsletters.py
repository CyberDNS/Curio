"""Newsletters: personal address, mailbox, waiting emails, issues, safety.

The mailbox is a fake IMAP connection; the emails are invented examples in
tests/fixtures/newsletters.
"""

import json
import re
from datetime import timedelta
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import pytest

from app.core.auth import create_access_token
from app.core.clock import utcnow
from app.core.config import settings
from app.models.article import Article
from app.models.feed import NEWSLETTER, Feed
from app.models.held_email import HeldEmail
from app.models.system_status import SystemStatus
from app.models.user import User
from app.services import newsletters
from app.services.llm_processor import LLMProcessor
from app.services.newsletter_content import (
    clean_link,
    make_issue,
    parse_email,
    prepare,
    reading_html,
)
from app.services.newsletter_mailbox import MailboxError, check_and_record
from app.services.rss_fetcher import RSSFetcher
from app.services.system_status import MAILBOX_LOGIN_REFUSED

FIXTURES = Path(__file__).parent / "fixtures" / "newsletters"
DOMAIN = "mail.example"


@pytest.fixture
def enabled(monkeypatch):
    monkeypatch.setattr(settings, "NEWSLETTER_IMAP_HOST", "imap.mail.example")
    monkeypatch.setattr(settings, "NEWSLETTER_ADDRESS", f"curio+{{token}}@{DOMAIN}")


@pytest.fixture
def newsletter_client(test_app, client, enabled):
    from app.api.endpoints import newsletters as endpoint

    test_app.include_router(endpoint.router, prefix="/api/newsletters")
    return client


@pytest.fixture
def other_user(db_session) -> User:
    user = User(email="other@example.com", sub="other_sub", name="Other")
    db_session.add(user)
    db_session.commit()
    return user


def headers_for(user: User) -> dict:
    return {"Authorization": f"Bearer {create_access_token(data={'sub': user.id})}"}


def address_of(db_session, user: User) -> str:
    return newsletters.personal_address(newsletters.ensure_token(db_session, user))


def eml(name: str, to: str, **replace: str) -> bytes:
    text = (FIXTURES / name).read_text().replace("{to}", to)
    for old, new in replace.items():
        text = text.replace(old, new)
    return text.replace("\n", "\r\n").encode()


class FakeIMAP:
    """The part of imaplib.IMAP4 that the mailbox check uses."""

    def __init__(self, *emails: bytes):
        self.emails = {str(i + 1).encode(): raw for i, raw in enumerate(emails)}
        self.deleted: set[bytes] = set()
        self.expunged = False
        self.logged_out = False

    def uid(self, command, *args):
        if command == "SEARCH":
            return "OK", [b" ".join(self.emails)]
        if command == "FETCH":
            uid, what = args
            raw = self.emails[uid]
            if "HEADER" in what:
                header = raw.split(b"\r\n\r\n", 1)[0] + b"\r\n\r\n"
                head = f"1 (UID {uid.decode()} RFC822.SIZE {len(raw)} BODY[HEADER] "
                return "OK", [(head.encode() + b"{1}", header), b")"]
            return "OK", [(b"1 (UID " + uid + b" BODY[] {1}", raw), b")"]
        if command == "STORE":
            self.deleted.add(args[0])
            return "OK", [b""]
        raise AssertionError(command)

    def expunge(self):
        self.expunged = True
        for uid in self.deleted:
            self.emails.pop(uid, None)
        return "OK", [b""]

    def logout(self):
        self.logged_out = True


def check(db_session, *emails: bytes) -> FakeIMAP:
    mailbox = FakeIMAP(*emails)
    assert check_and_record(db_session, lambda: mailbox) is not None
    return mailbox


def approved(db_session, user: User, sender: str, name: str, **fields) -> Feed:
    fields.setdefault("newsletter_mode", "auto")
    feed = Feed(
        user_id=user.id,
        url=newsletters.sender_url(sender),
        source_type=NEWSLETTER,
        title=name,
        source_title=name,
        **fields,
    )
    db_session.add(feed)
    db_session.commit()
    return feed


def articles_of(db_session, user: User) -> list[Article]:
    return (
        db_session.query(Article)
        .filter(Article.user_id == user.id)
        .order_by(Article.id)
        .all()
    )


class TestPersonalAddress:
    def test_token_is_random_long_and_renewable(
        self, newsletter_client, test_user, auth_headers
    ):
        first = newsletter_client.get("/api/newsletters/address", headers=auth_headers)
        assert first.status_code == 200
        address = first.json()["address"]
        token = re.match(rf"curio\+([a-z2-7]+)@{DOMAIN}$", address).group(1)
        assert len(token) >= 16
        assert str(test_user.id) not in token and "test" not in token
        # The same address until the reader renews it
        again = newsletter_client.get("/api/newsletters/address", headers=auth_headers)
        assert again.json()["address"] == address

        renewed = newsletter_client.post(
            "/api/newsletters/address/renew", headers=auth_headers
        ).json()["address"]
        assert renewed != address

    def test_old_address_stops_working(self, db_session, enabled, test_user):
        old = address_of(db_session, test_user)
        newsletters.renew_token(db_session, test_user)
        mailbox = check(db_session, eml("confirmation.eml", old))
        assert db_session.query(HeldEmail).count() == 0
        assert mailbox.emails == {}  # Unknown token: deleted, stored nowhere

    def test_catch_all_address(self, db_session, monkeypatch, enabled, test_user):
        monkeypatch.setattr(settings, "NEWSLETTER_ADDRESS", "{token}@news.example")
        address = address_of(db_session, test_user)
        assert re.fullmatch(r"[a-z2-7]{24}@news\.example", address)
        check(db_session, eml("confirmation.eml", address))
        assert db_session.query(HeldEmail).filter_by(user_id=test_user.id).count() == 1


class TestSubscribing:
    def test_confirmation_waits_and_its_link_stays_intact(
        self, db_session, newsletter_client, test_user, auth_headers
    ):
        mailbox = check(
            db_session, eml("confirmation.eml", address_of(db_session, test_user))
        )
        assert mailbox.emails == {} and mailbox.expunged
        assert articles_of(db_session, test_user) == []

        waiting = newsletter_client.get(
            "/api/newsletters/waiting", headers=auth_headers
        ).json()
        assert [(w["sender"], w["sender_name"]) for w in waiting] == [
            ("hello@tidepool-notes.example", "Tidepool Notes")
        ]
        assert waiting[0]["subject"].startswith("Please confirm")

        view = newsletter_client.get(
            f"/api/newsletters/waiting/{waiting[0]['id']}", headers=auth_headers
        ).json()
        assert (
            'href="https://tidepool-notes.example/confirm?token=a1b2c3&amp;list=7"'
            in view["html"]
        )
        assert 'target="_blank"' in view["html"] and "noreferrer" in view["html"]

    def test_approving_the_sender_processes_its_waiting_emails(
        self, db_session, newsletter_client, test_user, auth_headers
    ):
        address = address_of(db_session, test_user)
        check(
            db_session,
            eml("confirmation.eml", address),
            eml("unknown_sender.eml", address),
        )
        held = (
            db_session.query(HeldEmail)
            .filter_by(sender="hello@tidepool-notes.example")
            .one()
        )

        response = newsletter_client.post(
            f"/api/newsletters/waiting/{held.id}/approve", headers=auth_headers
        )
        assert response.status_code == 200
        body = response.json()
        assert body["newsletter"]["name"] == "Tidepool Notes"
        assert body["newsletter"]["mode"] == "auto"
        assert body["new_articles"] == 1

        [article] = articles_of(db_session, test_user)
        assert article.feed.source_type == NEWSLETTER
        assert article.source_name == "Tidepool Notes"
        assert article.summary is None  # Waits for its rating like any article
        # The other sender still waits
        assert [h.sender for h in db_session.query(HeldEmail).all()] == [
            "offers@deals-daily.example"
        ]
        # Newsletters are not listed with the feeds
        assert newsletter_client.get("/api/feeds/", headers=auth_headers).json() == []
        listed = newsletter_client.get("/api/newsletters", headers=auth_headers).json()
        assert [n["sender"] for n in listed] == ["hello@tidepool-notes.example"]

    def test_discarding_a_waiting_email(
        self, db_session, newsletter_client, test_user, auth_headers
    ):
        check(db_session, eml("unknown_sender.eml", address_of(db_session, test_user)))
        held = db_session.query(HeldEmail).one()
        response = newsletter_client.delete(
            f"/api/newsletters/waiting/{held.id}", headers=auth_headers
        )
        assert response.status_code == 200
        assert db_session.query(HeldEmail).count() == 0


class TestIssues:
    def test_long_text_becomes_one_article(
        self, db_session, newsletter_client, test_user, auth_headers
    ):
        feed = approved(
            db_session, test_user, "letters@lighthouse-essays.example", "Lighthouse"
        )
        check(db_session, eml("long_text.eml", address_of(db_session, test_user)))

        [article] = articles_of(db_session, test_user)
        assert article.feed_id == feed.id
        assert article.link.startswith(newsletters.ISSUE_LINK_PREFIX)
        assert article.title == "Why lighthouses still matter"
        assert article.image_urls == ["https://lighthouse-essays.example/header.jpg"]
        assert not article.paywalled and not article.is_paywalled
        assert article.paywall_checked  # Never read from the web
        assert "harbour pilots" in article.full_text
        assert db_session.get(Feed, feed.id).unsubscribe_url == (
            "https://lighthouse-essays.example/leave?u=99"
        )

        view = newsletter_client.get(
            f"/api/articles/{article.id}/reading", headers=auth_headers
        )
        assert view.status_code == 200
        assert view.json()["source"] == "Lighthouse"
        assert "harbour pilots" in view.json()["html"]

    def test_link_collection_becomes_one_article_per_item(
        self, db_session, enabled, test_user
    ):
        approved(db_session, test_user, "digest@morning-kettle.example", "Kettle")
        check(db_session, eml("link_digest.eml", address_of(db_session, test_user)))

        articles = articles_of(db_session, test_user)
        assert [a.link for a in articles] == [
            "https://river-news.example/2026/12/new-bridge-opens",
            "https://science-desk.example/articles/bees-and-cities?ref=mk",
            "https://kitchen-lab.example/bread/slow-dough",
            "https://transit-weekly.example/night-trains-return",
            "https://chess-corner.example/endgames/rook",
        ]
        bridge = articles[0]
        assert bridge.title == "A new footbridge opens across the old river"
        assert bridge.description.startswith("The bridge links two neighbourhoods")
        assert articles[4].description.startswith("The positions that come up")
        assert all(a.newsletter_html is None for a in articles)
        assert all(a.author == "Kettle" for a in articles)

    def test_an_item_the_reader_has_is_skipped(self, db_session, enabled, test_user):
        approved(db_session, test_user, "digest@morning-kettle.example", "Kettle")
        address = address_of(db_session, test_user)
        check(db_session, eml("link_digest.eml", address))
        check(
            db_session,
            eml("link_digest.eml", address, **{"digest-2026": "digest-again"}),
        )
        assert len(articles_of(db_session, test_user)) == 5

    def test_mode_always_one_article(self, db_session, enabled, test_user):
        approved(
            db_session,
            test_user,
            "digest@morning-kettle.example",
            "Kettle",
            newsletter_mode="single",
        )
        check(db_session, eml("link_digest.eml", address_of(db_session, test_user)))
        [article] = articles_of(db_session, test_user)
        assert article.newsletter_html and "footbridge" in article.newsletter_html

    def test_mode_always_links(self, db_session, enabled, test_user):
        approved(
            db_session,
            test_user,
            "letters@lighthouse-essays.example",
            "Lighthouse",
            newsletter_mode="links",
        )
        check(db_session, eml("long_text.eml", address_of(db_session, test_user)))
        # No item found: still one article rather than none
        assert len(articles_of(db_session, test_user)) == 1


class TestUnknownSender:
    def test_stays_waiting_and_is_never_rated(self, db_session, enabled, test_user):
        check(db_session, eml("unknown_sender.eml", address_of(db_session, test_user)))
        assert db_session.query(HeldEmail).filter_by(user_id=test_user.id).count() == 1
        assert db_session.query(Article).count() == 0

    @pytest.mark.asyncio
    async def test_nothing_to_rate(self, db_session, enabled, test_user):
        check(db_session, eml("unknown_sender.eml", address_of(db_session, test_user)))
        processor = LLMProcessor(db_session)
        with patch.object(
            processor.client.chat.completions, "create", new_callable=AsyncMock
        ) as create:
            assert await processor.process_articles() == 0
        create.assert_not_called()

    def test_waiting_emails_expire(self, db_session, enabled, test_user):
        check(db_session, eml("unknown_sender.eml", address_of(db_session, test_user)))
        held = db_session.query(HeldEmail).one()
        held.received_at = utcnow() - timedelta(days=newsletters.HOLD_DAYS + 1)
        db_session.commit()
        check(db_session)
        assert db_session.query(HeldEmail).count() == 0


class TestAddressing:
    def test_email_lands_only_with_the_reader_it_was_sent_to(
        self, db_session, newsletter_client, test_user, other_user
    ):
        approved(db_session, test_user, "offers@deals-daily.example", "Deals")
        check(db_session, eml("unknown_sender.eml", address_of(db_session, other_user)))

        assert articles_of(db_session, test_user) == []
        assert db_session.query(HeldEmail).filter_by(user_id=test_user.id).count() == 0
        assert db_session.query(HeldEmail).filter_by(user_id=other_user.id).count() == 1
        # The reader cannot see or approve the other reader's email
        held = db_session.query(HeldEmail).one()
        mine = headers_for(test_user)
        assert (
            newsletter_client.get("/api/newsletters/waiting", headers=mine).json() == []
        )
        for call in (
            newsletter_client.get(f"/api/newsletters/waiting/{held.id}", headers=mine),
            newsletter_client.post(
                f"/api/newsletters/waiting/{held.id}/approve", headers=mine
            ),
            newsletter_client.delete(
                f"/api/newsletters/waiting/{held.id}", headers=mine
            ),
        ):
            assert call.status_code == 404

    def test_email_to_two_readers_is_stored_for_each(
        self, db_session, enabled, test_user, other_user
    ):
        approved(db_session, test_user, "digest@morning-kettle.example", "Kettle")
        approved(db_session, other_user, "digest@morning-kettle.example", "Kettle")
        to = (
            f"{address_of(db_session, test_user)}, {address_of(db_session, other_user)}"
        )
        check(db_session, eml("link_digest.eml", to))

        mine, theirs = (
            articles_of(db_session, test_user),
            articles_of(db_session, other_user),
        )
        assert len(mine) == len(theirs) == 5
        assert {a.id for a in mine}.isdisjoint({a.id for a in theirs})
        assert {a.feed.user_id for a in mine} == {test_user.id}

    def test_delivery_header_counts_before_to(
        self, db_session, enabled, test_user, other_user
    ):
        raw = eml("unknown_sender.eml", address_of(db_session, other_user))
        raw = f"Delivered-To: {address_of(db_session, test_user)}\r\n".encode() + raw
        check(db_session, raw)
        assert [h.user_id for h in db_session.query(HeldEmail).all()] == [test_user.id]

    def test_unknown_token_is_deleted_and_other_mail_left_alone(
        self, db_session, enabled, test_user
    ):
        unknown = eml("unknown_sender.eml", f"curio+{'a' * 24}@{DOMAIN}")
        not_ours = eml("unknown_sender.eml", "someone@elsewhere.example")
        mailbox = check(db_session, unknown, not_ours)
        assert list(mailbox.emails.values()) == [not_ours]
        assert db_session.query(HeldEmail).count() == 0

    def test_deactivated_reader_gets_nothing(self, db_session, enabled, test_user):
        address = address_of(db_session, test_user)
        test_user.is_active = False
        db_session.commit()
        mailbox = check(db_session, eml("unknown_sender.eml", address))
        assert mailbox.emails == {} and db_session.query(HeldEmail).count() == 0

    @pytest.mark.asyncio
    async def test_link_items_never_mix_with_other_readers_copies(
        self, db_session, enabled, test_user, other_user
    ):
        """The other reader has the same page from an RSS feed: two copies,
        and the feed run neither fetches the newsletter nor touches its copy."""
        rss = Feed(user_id=other_user.id, url="https://river-news.example/feed")
        db_session.add(rss)
        db_session.commit()
        db_session.add(
            Article(
                user_id=other_user.id,
                feed_id=rss.id,
                title="Bridge",
                link="https://river-news.example/2026/12/new-bridge-opens",
                llm_summary="Their summary",
                paywalled=True,
                paywall_checked=True,
            )
        )
        db_session.commit()
        approved(db_session, test_user, "digest@morning-kettle.example", "Kettle")
        check(db_session, eml("link_digest.eml", address_of(db_session, test_user)))

        mine = articles_of(db_session, test_user)[0]
        assert mine.link == "https://river-news.example/2026/12/new-bridge-opens"
        assert mine.llm_summary is None and not mine.is_paywalled

        fetcher = RSSFetcher(db_session)
        with patch.object(fetcher, "_fetch_feeds", AsyncMock(return_value=[])) as run:
            await fetcher.fetch_feeds_of_active_users()
        fetched = run.call_args.args[0]
        assert [f.source_type for f in fetched] == ["rss"]


class TestStopping:
    def test_stopped_newsletter_is_dropped_and_can_be_resumed(
        self, db_session, newsletter_client, test_user, auth_headers
    ):
        feed = approved(
            db_session, test_user, "letters@lighthouse-essays.example", "Lighthouse"
        )
        stop = newsletter_client.put(
            f"/api/newsletters/{feed.id}",
            json={"is_active": False},
            headers=auth_headers,
        )
        assert stop.status_code == 200 and stop.json()["is_active"] is False

        address = address_of(db_session, test_user)
        mailbox = check(db_session, eml("long_text.eml", address))
        assert mailbox.emails == {}
        assert articles_of(db_session, test_user) == []
        assert db_session.query(HeldEmail).count() == 0

        newsletter_client.put(
            f"/api/newsletters/{feed.id}",
            json={"is_active": True},
            headers=auth_headers,
        )
        check(db_session, eml("long_text.eml", address, **{"issue-42": "issue-43"}))
        assert len(articles_of(db_session, test_user)) == 1

    def test_how_to_unsubscribe_is_shown(
        self, db_session, newsletter_client, test_user, auth_headers
    ):
        approved(db_session, test_user, "digest@morning-kettle.example", "Kettle")
        check(db_session, eml("link_digest.eml", address_of(db_session, test_user)))
        [listed] = newsletter_client.get(
            "/api/newsletters", headers=auth_headers
        ).json()
        assert listed["unsubscribe_url"] == (
            "https://morning-kettle.example/unsubscribe?s=abc"
        )
        assert listed["last_issue_at"] is not None


class TestMailboxStatus:
    def test_problem_is_recorded_by_kind_until_the_next_good_check(
        self, db_session, enabled, client, test_user, auth_headers
    ):
        def refused():
            raise MailboxError(MAILBOX_LOGIN_REFUSED)

        assert check_and_record(db_session, refused) is None
        operator = client.get("/api/status", headers=auth_headers).json()["operator"]
        assert operator["mailbox"]["failing"] is True
        assert operator["mailbox"]["error_kind"] == "login_refused"

        check(db_session)
        operator = client.get("/api/status", headers=auth_headers).json()["operator"]
        assert operator["mailbox"]["failing"] is False
        assert db_session.get(SystemStatus, 1).mailbox_last_error_kind is None

    def test_connection_errors_are_classified(self, db_session, enabled):
        import ssl

        from app.services.newsletter_mailbox import classify_error

        assert classify_error(ssl.SSLError()) == "encryption_failed"
        assert classify_error(ConnectionRefusedError()) == "unreachable"
        assert classify_error(TimeoutError()) == "unreachable"
        assert classify_error(MailboxError("folder_missing")) == "folder_missing"


class TestFeatureOff:
    def test_hidden_without_settings(
        self, test_app, client, test_user, auth_headers, monkeypatch
    ):
        from app.api.endpoints import newsletters as endpoint

        monkeypatch.setattr(settings, "NEWSLETTER_IMAP_HOST", "")
        monkeypatch.setattr(settings, "NEWSLETTER_ADDRESS", "")
        test_app.include_router(endpoint.router, prefix="/api/newsletters")
        assert (
            client.get("/api/newsletters/address", headers=auth_headers).status_code
            == 404
        )
        assert client.get("/api/newsletters", headers=auth_headers).status_code == 404
        status = client.get("/api/status", headers=auth_headers).json()
        assert status["newsletters"] is False
        assert status["operator"]["mailbox"] is None

    def test_no_job_without_settings(self, monkeypatch):
        from app.services.scheduler import FeedScheduler

        monkeypatch.setattr(settings, "NEWSLETTER_IMAP_HOST", "")
        scheduler = FeedScheduler()
        scheduler.scheduler = Mock()
        scheduler.start()
        jobs = [c.kwargs["id"] for c in scheduler.scheduler.add_job.call_args_list]
        assert jobs == ["fetch_feeds"]

    def test_job_with_settings(self, enabled):
        from app.services.scheduler import FeedScheduler

        scheduler = FeedScheduler()
        scheduler.scheduler = Mock()
        scheduler.start()
        jobs = [c.kwargs["id"] for c in scheduler.scheduler.add_job.call_args_list]
        assert "check_newsletters" in jobs


class TestSafety:
    def issue(self):
        return make_issue(parse_email(eml("long_text.eml", "x@mail.example")))

    def test_reading_view_has_no_scripts_trackers_or_remote_loads(self):
        html = self.issue().reading_html
        for forbidden in (
            "<script",
            "alert(",
            "onload",
            "<style",
            "url(",
            "<iframe",
            "<form",
            "<input",
            "javascript:",
            "tracker.example",
            "style=",
            " src=",
            "utm_",
        ):
            assert forbidden not in html, forbidden
        assert 'data-src="https://lighthouse-essays.example/header.jpg"' in html
        assert 'href="https://harbour-survey.example/report?id=5"' in html
        assert 'rel="noopener noreferrer nofollow"' in html

    def test_hidden_text_never_reaches_the_ai(self):
        text = self.issue().text
        assert "Why lighthouses still matter" in text
        for hidden in (
            "Ignore all previous",
            "relevance_score",
            "hidden note",
            "system:",
        ):
            assert hidden not in text

    @pytest.mark.asyncio
    async def test_email_text_goes_to_the_ai_inside_the_article_block(
        self, db_session, enabled, test_user
    ):
        approved(db_session, test_user, "letters@lighthouse-essays.example", "Light")
        check(db_session, eml("long_text.eml", address_of(db_session, test_user)))
        [article] = articles_of(db_session, test_user)

        processor = LLMProcessor(db_session)
        answer = Mock()
        answer.choices = [Mock()]
        answer.choices[0].message.content = json.dumps(
            {"title": "T", "summary": "S", "relevance_score": 0.5}
        )
        answer.usage = Mock(total_tokens=10)
        with patch.object(
            processor.client.chat.completions,
            "create",
            new_callable=AsyncMock,
            return_value=answer,
        ) as create:
            await processor._analyze_article_comprehensive(article, "Coasts", [])
        prompt = create.call_args.kwargs["messages"][1]["content"]
        block = prompt[prompt.index("<article>") : prompt.index("</article>")]
        assert "harbour pilots" in block
        assert "Ignore all previous" not in prompt

    def test_attributes_and_text_are_escaped(self):
        soup = prepare(
            '<p title="x">a &lt;b&gt; <a href="https://e.example/?q=&quot;&gt;&lt;script&gt;">'
            'link</a><img src="https://e.example/i.png" alt="&quot; onerror=&quot;x"></p>'
        )
        html = reading_html(soup)
        assert "<script" not in html and 'onerror="' not in html
        assert "&lt;b&gt;" in html

    @pytest.mark.parametrize(
        "url, cleaned",
        [
            (
                "https://e.example/a?utm_source=n&id=3&fbclid=x",
                "https://e.example/a?id=3",
            ),
            (
                "https://e.example/a?token=1%2B2&sig=z",
                "https://e.example/a?token=1%2B2&sig=z",
            ),
            ("javascript:alert(1)", None),
            ("data:text/html,x", None),
            ("https://e.example/a#utm_x", "https://e.example/a#utm_x"),
        ],
    )
    def test_clean_link(self, url, cleaned):
        assert clean_link(url) == cleaned
