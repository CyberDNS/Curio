"""A new reader's first steps: the setup on the front page and the first newspaper."""

from datetime import datetime

import pytest

from app.core.auth import create_access_token
from app.core.clock import utcnow
from app.models.article import Article
from app.models.feed import Feed
from app.models.newspaper import Newspaper
from app.models.user import User
from app.services import first_steps
from app.services.first_fetch import first_fetches
from app.services.system_status import get_status


@pytest.fixture
def api(authenticated_client, monkeypatch):
    from app.api.endpoints import feeds

    monkeypatch.setattr(feeds.limiter, "enabled", False)
    return authenticated_client


def sign_in(client, user: User):
    client.cookies.set("auth_token", create_access_token(data={"sub": user.id}))
    return client


def make_user(db, name) -> User:
    user = User(email=f"{name}@example.com", sub=f"sub-{name}", name=name)
    db.add(user)
    db.commit()
    return user


def add_feed(db, user, url="https://news.example/feed", **fields) -> Feed:
    feed = Feed(user_id=user.id, url=url, **{"source_type": "rss", **fields})
    db.add(feed)
    db.commit()
    return feed


def add_articles(db, user, feed, count, rated=0):
    for i in range(count):
        db.add(
            Article(
                user_id=user.id,
                feed_id=feed.id,
                title=f"Article {i}",
                link=f"https://news.example/{user.id}/{i}",
                summary="Rated" if i < rated else None,
            )
        )
    db.commit()


def add_edition(db, user, today):
    db.add(
        Newspaper(
            user_id=user.id,
            date=datetime.now().date(),
            structure={"today": today, "categories": {}, "widening": []},
        )
    )
    db.commit()


def steps(api) -> dict:
    response = api.get("/api/first-steps")
    assert response.status_code == 200
    return response.json()


# --- Who sees the setup --------------------------------------------------------


class TestWhoSeesIt:
    def test_a_reader_without_sources(self, api):
        assert steps(api)["step"] == "setup"

    def test_never_a_reader_with_sources(self, api, db_session, test_user):
        add_feed(db_session, test_user)
        assert steps(api)["step"] == "none"

    def test_every_reader_for_themselves(self, api, db_session, test_user):
        add_feed(db_session, test_user)
        other = make_user(db_session, "other")
        assert steps(sign_in(api, other))["step"] == "setup"

    def test_skipped_it_never_comes_back(self, api):
        assert api.post("/api/first-steps/skip").json()["step"] == "none"
        assert steps(api)["step"] == "none"

    def test_skipping_is_one_readers_only(self, api, db_session):
        api.post("/api/first-steps/skip")
        other = make_user(db_session, "other")
        assert steps(sign_in(api, other))["step"] == "setup"


# --- Sources added in the setup ------------------------------------------------


class TestSourcesInTheSetup:
    def test_wait_for_the_first_newspaper(self, api, first_fetch_runs):
        api.post("/api/feeds/?fetch_later=true", json={"url": "https://a.example/f"})
        api.post("/api/feeds/?fetch_later=true", json={"url": "https://b.example/f"})
        assert first_fetch_runs == []
        # The setup stays, although the reader has sources now
        assert steps(api) == {**steps(api), "step": "setup", "sources": 2}

    def test_from_a_feed_list_wait_too(self, api, first_fetch_runs):
        result = api.post(
            "/api/feeds/opml/import?fetch_later=true",
            json={"sources": [{"url": "https://a.example/f", "name": "A"}]},
        ).json()
        assert result["added"] == 1
        assert first_fetch_runs == []
        assert steps(api)["step"] == "setup"

    def test_a_reader_past_the_setup_gets_them_at_once(
        self, api, db_session, test_user, first_fetch_runs
    ):
        add_feed(db_session, test_user)
        created = api.post(
            "/api/feeds/?fetch_later=true", json={"url": "https://a.example/f"}
        ).json()
        assert first_fetch_runs == [{created["id"]}]
        assert steps(api)["step"] == "none"

    def test_after_skipping_they_are_fetched_at_once(self, api, first_fetch_runs):
        api.post("/api/first-steps/skip")
        created = api.post(
            "/api/feeds/?fetch_later=true", json={"url": "https://a.example/f"}
        ).json()
        assert first_fetch_runs == [{created["id"]}]


# --- Making the first newspaper ------------------------------------------------


class TestMakingIt:
    def test_needs_a_source(self, api, first_fetch_runs):
        assert api.post("/api/first-steps/start").status_code == 400
        assert first_fetch_runs == []
        assert steps(api)["step"] == "setup"

    def test_fetches_the_readers_sources(
        self, api, db_session, test_user, first_fetch_runs
    ):
        feed = add_feed(db_session, test_user)
        other = make_user(db_session, "other")
        add_feed(db_session, other, "https://other.example/feed")
        api.post("/api/first-steps/start")
        assert first_fetch_runs == [{feed.id}]

    def test_counts_the_articles_rated(self, api, db_session, test_user):
        feed = add_feed(db_session, test_user)
        api.post("/api/first-steps/start")
        add_articles(db_session, test_user, feed, 40, rated=24)
        # Another reader's articles do not count
        other = make_user(db_session, "other")
        add_articles(db_session, other, add_feed(db_session, other), 5, rated=5)
        first_fetches._running = {feed.id: test_user.id}
        answer = steps(api)
        assert answer["step"] == "making"
        assert (answer["rated"], answer["articles"]) == (24, 40)
        assert answer["problem"] is None

    def test_done_once_the_edition_has_stories_and_never_back(
        self, api, db_session, test_user
    ):
        feed = add_feed(db_session, test_user)
        api.post("/api/first-steps/start")
        add_articles(db_session, test_user, feed, 3, rated=3)
        # Rated, but the edition is not made yet
        assert steps(api)["step"] == "making"
        add_edition(db_session, test_user, today=[1, 2])
        assert steps(api)["step"] == "none"
        db_session.query(Newspaper).delete()
        db_session.query(Article).delete()
        db_session.query(Feed).delete()
        db_session.commit()
        assert steps(api)["step"] == "none"
        assert first_steps.get_state(db_session, test_user.id) == first_steps.DONE

    def test_cannot_start_twice(self, api, db_session, test_user):
        add_feed(db_session, test_user)
        api.post("/api/first-steps/start")
        assert api.post("/api/first-steps/start").status_code == 409


# --- When it cannot be made ----------------------------------------------------


class TestProblems:
    def test_an_edition_without_stories(self, api, db_session, test_user):
        feed = add_feed(db_session, test_user)
        api.post("/api/first-steps/start")
        add_articles(db_session, test_user, feed, 3, rated=3)
        add_edition(db_session, test_user, today=[])
        answer = steps(api)
        assert (answer["step"], answer["problem"]) == ("making", "edition_empty")

    def test_no_source_could_be_read(self, api, db_session, test_user):
        feed = add_feed(db_session, test_user)
        api.post("/api/first-steps/start")
        feed.last_error = "Not found"
        feed.last_error_at = feed.failing_since = utcnow()
        db_session.commit()
        assert steps(api)["problem"] == "sources_unreadable"

    def test_back_to_the_sources(self, api, db_session, test_user):
        feed = add_feed(db_session, test_user)
        api.post("/api/first-steps/start")
        feed.last_error_at = feed.failing_since = utcnow()
        db_session.commit()
        assert api.post("/api/first-steps/reopen").json()["step"] == "setup"

    def test_a_rejected_key_for_the_administrator(self, api, db_session, test_user):
        feed = add_feed(db_session, test_user)
        api.post("/api/first-steps/start")
        add_articles(db_session, test_user, feed, 5)
        status = get_status(db_session)
        status.ai_failing_since = utcnow()
        status.ai_last_error_kind = "key_rejected"
        db_session.commit()
        answer = steps(api)
        assert answer["problem"] == "ai_failing"
        assert answer["ai_error_kind"] == "key_rejected"

    def test_other_readers_are_not_told_the_details(self, api, db_session, test_user):
        other = make_user(db_session, "other")
        feed = add_feed(db_session, other)
        sign_in(api, other)
        api.post("/api/first-steps/start")
        add_articles(db_session, other, feed, 5)
        status = get_status(db_session)
        status.ai_failing_since = utcnow()
        status.ai_last_error_kind = "key_rejected"
        db_session.commit()
        answer = steps(api)
        assert answer["problem"] == "ai_failing"
        assert answer["ai_error_kind"] is None

    def test_daily_limit_reached(self, api, db_session, test_user, monkeypatch):
        from app.services import ai_usage

        feed = add_feed(db_session, test_user)
        api.post("/api/first-steps/start")
        add_articles(db_session, test_user, feed, 5)
        monkeypatch.setattr(ai_usage, "limit_reached", lambda db, user_id: True)
        answer = steps(api)
        assert answer["problem"] == "limit_reached"
        assert answer["resets_at"]

    def test_no_problem_while_still_working(self, api, db_session, test_user):
        feed = add_feed(db_session, test_user)
        api.post("/api/first-steps/start")
        feed.last_error_at = feed.failing_since = utcnow()
        db_session.commit()
        first_fetches._running = {feed.id: test_user.id}
        assert steps(api)["problem"] is None

    def test_a_restart_before_fetching_tries_again(
        self, api, db_session, test_user, first_fetch_runs
    ):
        feed = add_feed(db_session, test_user)
        first_steps.set_state(db_session, test_user.id, first_steps.MAKING)
        answer = steps(api)
        assert answer["problem"] is None
        assert first_fetch_runs == [{feed.id}]
