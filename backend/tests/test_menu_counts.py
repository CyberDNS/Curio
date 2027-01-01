"""The menu's counts: stories not yet seen in each section of today's edition.

A story is seen as soon as any of its articles was seen, opened or dismissed,
also when another article leads it now; since an update only the update and
what joined it count. The same rule marks a listed article as seen for the
"New" mark.
"""

import pytest

from app.core.clock import utcnow
from app.models.article import Article
from app.models.category import Category


@pytest.fixture
def tech(db_session, test_user) -> Category:
    category = Category(user_id=test_user.id, name="Tech", slug="tech", display_order=1)
    db_session.add(category)
    db_session.commit()
    return category


def make_article(db_session, user, category, name, score=0.75, **fields) -> Article:
    article = Article(
        user_id=user.id,
        category_id=category.id,
        title=name,
        link=f"https://example.com/{name}",
        published_date=utcnow(),
        created_at=utcnow(),
        relevance_score=score,
        summary="Summary",
        is_duplicate=False,
        **fields,
    )
    db_session.add(article)
    db_session.commit()
    return article


def make_story(db_session, user, category, name):
    """A story led by ``lead``, with ``other`` from a second source."""
    lead = make_article(db_session, user, category, f"{name}-lead", 0.8)
    other = make_article(
        db_session, user, category, f"{name}-other", 0.7, duplicate_of_id=lead.id
    )
    return lead, other


def counts(client) -> dict[str, int]:
    return client.get("/api/articles/unread-counts").json()


def today_cards(client) -> list[dict]:
    paper = client.get("/api/newspapers/today").json()
    return client.get(
        f"/api/newspapers/{paper['id']}/articles", params={"section": "today"}
    ).json()


class TestStoryLevel:
    def test_story_seen_through_another_article_is_not_counted(
        self, authenticated_client, db_session, test_user, tech
    ):
        lead, other = make_story(db_session, test_user, tech, "seen")
        new_lead, _ = make_story(db_session, test_user, tech, "new")
        authenticated_client.get("/api/newspapers/today")

        authenticated_client.post(
            "/api/articles/mark-shown", json={"article_ids": [other.id]}
        )

        assert counts(authenticated_client)["today"] == 1
        cards = {c["id"]: c for c in today_cards(authenticated_client)}
        assert cards[lead.id]["is_shown"] is True  # no "New" mark
        assert cards[new_lead.id]["is_shown"] is False

    @pytest.mark.parametrize("state", ["is_read", "is_dismissed"])
    def test_story_opened_or_dismissed_through_another_article_is_not_counted(
        self, authenticated_client, db_session, test_user, tech, state
    ):
        lead, other = make_story(db_session, test_user, tech, "a")
        authenticated_client.get("/api/newspapers/today")

        setattr(other, state, True)
        db_session.commit()

        assert counts(authenticated_client)["today"] == 0

    def test_a_story_counts_once_whatever_the_edition_lists(
        self, authenticated_client, db_session, test_user, tech
    ):
        make_story(db_session, test_user, tech, "a")
        make_story(db_session, test_user, tech, "b")
        authenticated_client.get("/api/newspapers/today")

        assert counts(authenticated_client)["today"] == 2

    def test_since_an_update_only_the_update_counts(
        self, authenticated_client, db_session, test_user, tech
    ):
        seen = make_article(
            db_session, test_user, tech, "seen", 0.8, is_shown=True, seen_at=utcnow()
        )
        update = make_article(
            db_session, test_user, tech, "update", 0.8, update_of_id=seen.id
        )
        seen.duplicate_of_id = update.id
        db_session.commit()
        authenticated_client.get("/api/newspapers/today")

        # What the reader saw before the update does not make the update seen
        assert counts(authenticated_client)["today"] == 1
        cards = {c["id"]: c for c in today_cards(authenticated_client)}
        assert cards[update.id]["is_shown"] is False

        authenticated_client.post(
            "/api/articles/mark-shown", json={"article_ids": [update.id]}
        )
        assert counts(authenticated_client)["today"] == 0


class TestAfterReading:
    @pytest.mark.parametrize("action", ["seen", "opened", "dismissed"])
    def test_counts_follow_seeing_opening_and_dismissing(
        self, authenticated_client, db_session, test_user, tech, action
    ):
        a, _ = make_story(db_session, test_user, tech, "a")
        make_story(db_session, test_user, tech, "b")
        authenticated_client.get("/api/newspapers/today")
        assert counts(authenticated_client)["today"] == 2

        if action == "seen":
            authenticated_client.post(
                "/api/articles/mark-shown", json={"article_ids": [a.id]}
            )
        elif action == "opened":
            authenticated_client.post(f"/api/articles/{a.id}/open")
        else:
            authenticated_client.put(
                f"/api/articles/{a.id}", json={"is_dismissed": True}
            )

        assert counts(authenticated_client)["today"] == 1

    def test_brought_back_story_stays_seen(
        self, authenticated_client, db_session, test_user, tech
    ):
        a, _ = make_story(db_session, test_user, tech, "a")
        authenticated_client.get("/api/newspapers/today")

        authenticated_client.put(f"/api/articles/{a.id}", json={"is_dismissed": True})
        authenticated_client.put(f"/api/articles/{a.id}", json={"is_dismissed": False})

        # It was on screen to be dismissed
        assert counts(authenticated_client)["today"] == 0

    def test_section_counts_stories_not_yet_seen(
        self, authenticated_client, db_session, test_user, tech
    ):
        # More stories than Today has places: the rest go to the section
        stories = [make_story(db_session, test_user, tech, f"s{i}") for i in range(8)]
        authenticated_client.get("/api/newspapers/today")
        paper = authenticated_client.get("/api/newspapers/today").json()
        section_ids = paper["structure"]["categories"]["tech"]
        assert section_ids
        assert counts(authenticated_client)["tech"] == len(section_ids)

        others = [o.id for lead, o in stories if lead.id in section_ids]
        authenticated_client.post(
            "/api/articles/mark-shown", json={"article_ids": others}
        )

        assert counts(authenticated_client)["tech"] == 0
