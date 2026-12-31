"""Loosely related stories (score band 0.4-0.6) added to Today."""

import json
from unittest.mock import patch

import pytest

from app.core.clock import utcnow
from app.models.article import Article
from app.models.category import Category
from app.models.settings import UserSettings
from app.services.newspaper_generator import NewspaperGenerator
from app.services.widening import (
    WIDEN_FEW,
    WIDEN_MORE,
    WIDEN_OFF,
    widen_view,
    widening_count,
)

# Embeddings: the same direction is the same subject
SPORT = [1.0, 0.0, 0.0]
GARDENING = [0.0, 1.0, 0.0]
COOKING = [0.0, 0.0, 1.0]


@pytest.fixture(autouse=True)
def no_ai():
    """Putting the page together never asks the AI."""
    with patch(
        "app.services.downvote_handler.create_chat_client",
        side_effect=AssertionError("no AI call while putting the page together"),
    ):
        yield


@pytest.fixture
def tech(db_session, test_user):
    category = Category(
        user_id=test_user.id, name="Technology", slug="tech", display_order=1
    )
    db_session.add(category)
    db_session.commit()
    return category


def add(db, user, category=None, score=0.8, embedding=None, **fields) -> Article:
    n = db.query(Article).count()
    article = Article(
        user_id=user.id,
        category_id=category.id if category else None,
        title=fields.pop("title", f"Article {n}"),
        link=f"https://example.com/{n}",
        published_date=utcnow(),
        created_at=utcnow(),
        relevance_score=score,
        summary="Summary",
        title_embedding=json.dumps(embedding) if embedding else None,
        **fields,
    )
    db.add(article)
    db.commit()
    return article


def regulars(db, user, category, count, score=0.95):
    """Regular front-page stories, each about a subject of its own."""
    return [
        add(db, user, category, score, embedding=[1.0, 1.0, float(i + 2)])
        for i in range(count)
    ]


def set_choice(db, user, value):
    setting = (
        db.query(UserSettings)
        .filter(UserSettings.user_id == user.id, UserSettings.key == "widen_view")
        .first()
    )
    if setting:
        setting.value = value
    else:
        db.add(UserSettings(user_id=user.id, key="widen_view", value=value))
    db.commit()


async def build(db, user):
    return await NewspaperGenerator(db).generate_newspaper_for_user(user.id)


def sections(paper) -> set[int]:
    return {i for ids in paper.structure["categories"].values() for i in ids}


class TestShare:
    @pytest.mark.parametrize(
        "choice, regular, expected",
        [
            (WIDEN_OFF, 10, 0),
            (WIDEN_FEW, 0, 0),
            (WIDEN_FEW, 1, 1),
            (WIDEN_FEW, 10, 1),
            (WIDEN_FEW, 20, 2),
            (WIDEN_FEW, 30, 3),
            (WIDEN_FEW, 60, 3),
            (WIDEN_MORE, 0, 0),
            (WIDEN_MORE, 3, 1),
            (WIDEN_MORE, 10, 2),
            (WIDEN_MORE, 20, 4),
            (WIDEN_MORE, 60, 5),
        ],
    )
    def test_share_per_choice(self, choice, regular, expected):
        assert widening_count(choice, regular) == expected

    def test_default_is_few(self, db_session, test_user):
        assert widen_view(db_session, test_user.id) == WIDEN_FEW
        set_choice(db_session, test_user, "nonsense")
        assert widen_view(db_session, test_user.id) == WIDEN_FEW
        set_choice(db_session, test_user, "More")
        assert widen_view(db_session, test_user.id) == WIDEN_MORE


class TestSelection:
    @pytest.mark.asyncio
    async def test_few_picks_the_best_loosely_related_story(
        self, db_session, test_user, tech
    ):
        regular = regulars(db_session, test_user, tech, 5)
        best = add(db_session, test_user, tech, 0.55, embedding=GARDENING)
        add(db_session, test_user, tech, 0.45, embedding=COOKING)
        add(db_session, test_user, tech, 0.35, embedding=SPORT)  # too far

        paper = await build(db_session, test_user)

        assert paper.structure["widening"] == [best.id]
        assert set(paper.structure["today"]) == {a.id for a in regular} | {best.id}
        # Only on the front page, never in a section
        assert best.id not in sections(paper)

    @pytest.mark.asyncio
    async def test_more_takes_a_larger_share(self, db_session, test_user, tech):
        regulars(db_session, test_user, tech, 9)
        regulars(db_session, test_user, None, 1)
        for i, embedding in enumerate([GARDENING, COOKING, SPORT]):
            add(db_session, test_user, tech, 0.5 + i / 100, embedding=embedding)
        set_choice(db_session, test_user, WIDEN_MORE)

        paper = await build(db_session, test_user)

        assert len(paper.structure["widening"]) == 2

    @pytest.mark.asyncio
    async def test_capped(self, db_session, test_user, tech):
        regulars(db_session, test_user, tech, 3)
        for i in range(8):
            add(db_session, test_user, None, 0.5, embedding=[0.0, 1.0, float(i)])
        set_choice(db_session, test_user, WIDEN_MORE)

        paper = await build(db_session, test_user)

        assert len(paper.structure["widening"]) == 1

    @pytest.mark.asyncio
    async def test_none_without_regular_stories(self, db_session, test_user, tech):
        add(db_session, test_user, tech, 0.5, embedding=GARDENING)

        paper = await build(db_session, test_user)

        assert paper.structure["widening"] == []
        assert paper.structure["today"] == []

    @pytest.mark.asyncio
    async def test_none_without_candidates(self, db_session, test_user, tech):
        regulars(db_session, test_user, tech, 3)

        paper = await build(db_session, test_user)

        assert paper.structure["widening"] == []
        assert len(paper.structure["today"]) == 3

    @pytest.mark.asyncio
    async def test_off_shows_none(self, db_session, test_user, tech):
        regulars(db_session, test_user, tech, 3)
        add(db_session, test_user, tech, 0.5, embedding=GARDENING)
        set_choice(db_session, test_user, WIDEN_OFF)

        paper = await build(db_session, test_user)

        assert paper.structure["widening"] == []
        assert len(paper.structure["today"]) == 3

    @pytest.mark.asyncio
    async def test_opened_or_dismissed_story_not_picked(
        self, db_session, test_user, tech
    ):
        regulars(db_session, test_user, tech, 3)
        add(db_session, test_user, tech, 0.55, embedding=GARDENING, is_read=True)
        add(db_session, test_user, tech, 0.55, embedding=COOKING, is_dismissed=True)

        paper = await build(db_session, test_user)

        assert paper.structure["widening"] == []

    @pytest.mark.asyncio
    async def test_one_story_per_subject(self, db_session, test_user, tech):
        regulars(db_session, test_user, tech, 3)
        lead = add(db_session, test_user, tech, 0.55, embedding=GARDENING)
        add(
            db_session,
            test_user,
            tech,
            0.5,
            embedding=GARDENING,
            is_duplicate=True,
            duplicate_of_id=lead.id,
        )
        set_choice(db_session, test_user, WIDEN_MORE)

        paper = await build(db_session, test_user)

        assert paper.structure["widening"] == [lead.id]


class TestDownvotes:
    @pytest.mark.asyncio
    async def test_downvoted_story_never_picked(self, db_session, test_user, tech):
        regulars(db_session, test_user, tech, 3)
        add(db_session, test_user, tech, 0.55, embedding=GARDENING, user_vote=-1)

        paper = await build(db_session, test_user)

        assert paper.structure["widening"] == []

    @pytest.mark.asyncio
    async def test_story_lowered_for_downvotes_never_picked(
        self, db_session, test_user, tech
    ):
        regulars(db_session, test_user, tech, 3)
        add(
            db_session,
            test_user,
            tech,
            0.7,
            adjusted_relevance_score=0.5,
            score_adjustment_reason="Similar to downvoted content",
        )

        paper = await build(db_session, test_user)

        assert paper.structure["widening"] == []

    @pytest.mark.asyncio
    async def test_downvote_after_rating_counts(self, db_session, test_user, tech):
        """The stored score knows nothing of a later down-vote: the page
        compares with the down-votes as they are now."""
        regulars(db_session, test_user, tech, 3)
        candidate = add(db_session, test_user, tech, 0.55, embedding=GARDENING)
        # Rated first, then the reader voted down an article on that subject
        # (which is older, so it is not in the page itself)
        old = add(db_session, test_user, None, 0.9, embedding=[0.1, 1.0, 0.0])
        old.created_at = utcnow().replace(year=2000)
        old.user_vote = -1
        db_session.commit()
        assert candidate.adjusted_relevance_score is None

        paper = await build(db_session, test_user)

        assert paper.structure["widening"] == []

    @pytest.mark.asyncio
    async def test_unrelated_downvote_does_not_count(self, db_session, test_user, tech):
        regulars(db_session, test_user, tech, 3)
        candidate = add(db_session, test_user, tech, 0.55, embedding=GARDENING)
        old = add(db_session, test_user, None, 0.9, embedding=COOKING, user_vote=-1)
        old.created_at = utcnow().replace(year=2000)
        db_session.commit()

        paper = await build(db_session, test_user)

        assert paper.structure["widening"] == [candidate.id]

    @pytest.mark.asyncio
    async def test_placed_story_leaves_after_a_similar_downvote(
        self, db_session, test_user, tech
    ):
        regular = regulars(db_session, test_user, tech, 3)
        candidate = add(db_session, test_user, tech, 0.55, embedding=GARDENING)
        paper = await build(db_session, test_user)
        assert paper.structure["widening"] == [candidate.id]

        add(db_session, test_user, None, 0.9, embedding=GARDENING, user_vote=-1)
        paper = await build(db_session, test_user)

        assert paper.structure["widening"] == []
        assert candidate.id not in paper.structure["today"]
        assert candidate.id not in sections(paper)
        # Regular stories stay, as always
        assert {a.id for a in regular} <= set(paper.structure["today"])

        # ...and it does not come back on a later build
        paper = await build(db_session, test_user)
        assert candidate.id not in paper.structure["today"]
        assert candidate.id not in sections(paper)

    @pytest.mark.asyncio
    async def test_placed_story_leaves_when_voted_down(
        self, db_session, test_user, tech
    ):
        regulars(db_session, test_user, tech, 3)
        candidate = add(db_session, test_user, tech, 0.55, embedding=GARDENING)
        await build(db_session, test_user)

        candidate.user_vote = -1
        db_session.commit()
        paper = await build(db_session, test_user)

        assert candidate.id not in paper.structure["today"]
        assert candidate.id not in sections(paper)


class TestPlacedStories:
    @pytest.mark.asyncio
    async def test_switching_off_removes_placed_stories(
        self, db_session, test_user, tech
    ):
        regulars(db_session, test_user, tech, 3)
        candidate = add(db_session, test_user, tech, 0.55, embedding=GARDENING)
        await build(db_session, test_user)

        set_choice(db_session, test_user, WIDEN_OFF)
        paper = await build(db_session, test_user)
        assert paper.structure["widening"] == []
        assert candidate.id not in paper.structure["today"]
        assert candidate.id not in sections(paper)

        paper = await build(db_session, test_user)
        assert candidate.id not in paper.structure["today"]

        # Switched on again, it may be added again
        set_choice(db_session, test_user, WIDEN_FEW)
        paper = await build(db_session, test_user)
        assert paper.structure["widening"] == [candidate.id]

    @pytest.mark.asyncio
    async def test_placed_story_stays_put(self, db_session, test_user, tech):
        regulars(db_session, test_user, tech, 3)
        first = add(db_session, test_user, tech, 0.45, embedding=GARDENING)
        await build(db_session, test_user)

        # A better candidate turns up: the page does not swap the first out
        add(db_session, test_user, tech, 0.58, embedding=COOKING)
        paper = await build(db_session, test_user)

        assert paper.structure["widening"] == [first.id]
        assert first.id in paper.structure["today"]

    @pytest.mark.asyncio
    async def test_opened_story_goes_to_its_section(self, db_session, test_user, tech):
        regulars(db_session, test_user, tech, 3)
        candidate = add(db_session, test_user, tech, 0.55, embedding=GARDENING)
        await build(db_session, test_user)

        candidate.is_read = True
        db_session.commit()
        paper = await build(db_session, test_user)

        assert candidate.id not in paper.structure["today"]
        assert candidate.id not in paper.structure["widening"]
        assert candidate.id in paper.structure["categories"]["tech"]

    @pytest.mark.asyncio
    async def test_seen_story_keeps_its_place(self, db_session, test_user, tech):
        regulars(db_session, test_user, tech, 3)
        candidate = add(db_session, test_user, tech, 0.55, embedding=GARDENING)
        await build(db_session, test_user)

        candidate.is_shown = True
        db_session.commit()
        paper = await build(db_session, test_user)

        assert paper.structure["widening"] == [candidate.id]
        assert candidate.id in paper.structure["today"]

    @pytest.mark.asyncio
    async def test_new_story_takes_the_place_of_a_seen_one(
        self, db_session, test_user, tech
    ):
        regulars(db_session, test_user, tech, 3)
        seen = add(db_session, test_user, tech, 0.55, embedding=GARDENING)
        await build(db_session, test_user)
        seen.is_shown = True
        db_session.commit()

        newer = add(db_session, test_user, tech, 0.45, embedding=COOKING)
        paper = await build(db_session, test_user)

        assert paper.structure["widening"] == [newer.id]
        assert seen.id not in paper.structure["today"]
        # Pushed off, it stays findable in its section
        assert seen.id in paper.structure["categories"]["tech"]

        # Nothing new: it does not come back as a regular story either
        today_before = list(paper.structure["today"])
        paper = await build(db_session, test_user)
        assert paper.structure["today"] == today_before
        assert seen.id not in paper.structure["today"]
        assert seen.id in paper.structure["categories"]["tech"]

    @pytest.mark.asyncio
    async def test_old_edition_without_widening_loads(
        self, db_session, test_user, tech, authenticated_client
    ):
        regular = regulars(db_session, test_user, tech, 2)
        paper = await build(db_session, test_user)
        paper.structure = {"today": [regular[0].id], "categories": {"tech": []}}
        db_session.commit()

        response = authenticated_client.get("/api/newspapers/today")

        assert response.status_code == 200
        assert response.json()["structure"]["widening"] == []


class TestApi:
    @pytest.mark.asyncio
    async def test_widening_story_is_marked(
        self, db_session, test_user, tech, authenticated_client
    ):
        regular = regulars(db_session, test_user, tech, 3)
        candidate = add(db_session, test_user, tech, 0.55, embedding=GARDENING)
        loose = add(db_session, test_user, None, 0.5, embedding=COOKING)
        set_choice(db_session, test_user, WIDEN_MORE)

        paper = authenticated_client.get(
            "/api/newspapers/today", params={"fresh": "true"}
        ).json()
        assert set(paper["structure"]["widening"]) == {candidate.id}

        articles = authenticated_client.get(
            f"/api/newspapers/{paper['id']}/articles", params={"section": "today"}
        ).json()
        marks = {
            a["id"]: (a["widens_view"], a["widens_view_section"]) for a in articles
        }
        assert marks[candidate.id] == (True, "Technology")
        for article in regular:
            assert marks[article.id] == (False, None)
        assert loose.id not in marks

    @pytest.mark.asyncio
    async def test_mark_without_section(
        self, db_session, test_user, tech, authenticated_client
    ):
        regulars(db_session, test_user, tech, 3)
        loose = add(db_session, test_user, None, 0.5, embedding=COOKING)

        paper = authenticated_client.get(
            "/api/newspapers/today", params={"fresh": "true"}
        ).json()
        articles = authenticated_client.get(
            f"/api/newspapers/{paper['id']}/articles", params={"section": "today"}
        ).json()

        mark = next(a for a in articles if a["id"] == loose.id)
        assert (mark["widens_view"], mark["widens_view_section"]) == (True, None)
