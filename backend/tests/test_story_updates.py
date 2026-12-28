"""A story that develops comes back as an update.

A new article on a story the reader has already opened or dismissed costs one
short AI call: a repeat of what the story said stays hidden under it, a
development brings the story back once, marked as an update and linked to the
article the reader saw.
"""

import json
from datetime import timedelta
from unittest.mock import AsyncMock, Mock, patch

import pytest

from app.core.clock import utcnow
from app.models.article import Article
from app.services import llm_processor
from app.services.duplicate_detector import STORY_WINDOW_DAYS
from app.services.llm_processor import LLMProcessor
from app.services.rate_limiter import TokenBucketRateLimiter
from app.services.story_updates import UPDATE_SYSTEM_PROMPT, is_update
from tests.test_stories import (
    bag_of_words,
    generate,
    headers_for,
    make_article,
    make_category,
    make_feed,
    make_user,
    section_ids,
)

SUBJECT = "Battery maker opens storage plant in Lyon"


@pytest.fixture(autouse=True)
def token_limit(monkeypatch):
    monkeypatch.setattr(
        llm_processor, "_shared_rate_limiter", TokenBucketRateLimiter(10_000_000)
    )


class World:
    """One reader with a battery story, and a stand-in for the AI."""

    def __init__(self, db):
        self.db = db
        self.reader = make_user(db, 1)
        self.science = make_category(db, self.reader)
        self.feeds = {
            name: make_feed(db, self.reader, name)
            for name in ("Morning Post", "Science Weekly", "Le Quotidien", "Wire")
        }
        # title -> (English subject line, language, verdict on an update call)
        self.articles: dict[str, tuple[str, str, str | Exception]] = {}
        self.calls: list[tuple[str, str]] = []

    def seen_story(self, created_at=None) -> Article:
        article = make_article(
            self.db,
            self.reader,
            self.feeds["Morning Post"],
            self.science,
            "A battery that charges in five minutes",
            score=0.9,
            subject_en=SUBJECT,
            language="en",
            title_embedding=json.dumps(bag_of_words(SUBJECT)),
        )
        if created_at is not None:
            article.created_at = created_at
            self.db.commit()
        return article

    def arrives(
        self, title, feed, verdict="repeat", subject=SUBJECT, language="en"
    ) -> Article:
        """A new, not yet rated article on the story."""
        self.articles[title] = (subject, language, verdict)
        return make_article(
            self.db, self.reader, self.feeds[feed], None, title, summary=None
        )

    async def create(self, **kwargs):
        system, user = (m["content"] for m in kwargs["messages"])
        if system == UPDATE_SYSTEM_PROMPT:
            self.calls.append(("update", user))
            new = user.split("The new article:")[1]
            verdict = next(v for t, (_, _, v) in self.articles.items() if t in new)
            if isinstance(verdict, Exception):
                raise verdict
            content = json.dumps({"verdict": verdict})
        else:
            self.calls.append(("rate", user))
            title = next(t for t in self.articles if t in user)
            subject, language, _ = self.articles[title]
            content = json.dumps(
                {
                    "title": title,
                    "summary": f"What {title} says.",
                    "category_id": self.science.id,
                    "relevance_score": 0.85,
                    "language": language,
                    "subject_en": subject,
                }
            )
        return Mock(choices=[Mock(message=Mock(content=content))], usage=None)

    async def process(self) -> int:
        async def embed(model, input):
            return Mock(data=[Mock(embedding=bag_of_words(input))])

        processor = LLMProcessor(self.db)
        with (
            patch.object(
                processor.client.chat.completions,
                "create",
                AsyncMock(side_effect=self.create),
            ),
            patch.object(
                processor.duplicate_detector.client.embeddings,
                "create",
                side_effect=embed,
            ),
        ):
            processed = await processor.process_articles()
        self.db.expire_all()
        return processed

    def update_calls(self) -> list[str]:
        return [user for kind, user in self.calls if kind == "update"]

    def read(self, article: Article) -> None:
        article.is_read = True
        self.db.commit()

    async def paper(self):
        return await generate(self.db, self.reader)


def listed(paper) -> list[int]:
    return paper.structure["today"] + sorted(section_ids(paper))


@pytest.fixture
def world(db_session):
    return World(db_session)


@pytest.fixture
async def seen(world):
    """The battery story was on today's front page and the reader opened it."""
    story = world.seen_story()
    paper = await world.paper()
    assert story.id in paper.structure["today"]
    world.read(story)
    paper = await world.paper()
    assert story.id in section_ids(paper)
    return story


@pytest.mark.asyncio
class TestRepeat:
    async def test_repeat_of_a_seen_story_stays_hidden(self, world, seen):
        before = (await world.paper()).structure
        repeat = world.arrives("Five-minute battery is real", "Science Weekly")

        assert await world.process() == 1

        # One extra call, with what the story already said
        assert len(world.update_calls()) == 1
        assert "A battery that charges in five minutes" in world.update_calls()[0]
        assert repeat.story_id == seen.story_id
        assert repeat.update_of_id is None
        # Today and the sections do not change
        after = (await world.paper()).structure
        assert after == before
        assert repeat.id not in listed(await world.paper())

    async def test_new_article_on_an_unseen_story_costs_no_extra_call(self, world):
        story = world.seen_story()
        joined = world.arrives("Five-minute battery is real", "Science Weekly", "new")

        assert await world.process() == 1

        assert world.update_calls() == []
        assert joined.story_id == story.story_id
        assert joined.update_of_id is None
        assert len(listed(await world.paper())) == 1

    @pytest.mark.parametrize(
        "verdict", [RuntimeError("AI down"), "maybe", "", "{not json"]
    )
    async def test_no_decision_counts_as_a_repeat(self, world, seen, verdict):
        before = (await world.paper()).structure
        article = world.arrives("Five-minute battery is real", "Wire", verdict)

        # The rating counts; the failed check does not undo it
        assert await world.process() == 1

        assert len(world.update_calls()) == 1
        assert article.story_id == seen.story_id
        assert article.update_of_id is None
        assert (await world.paper()).structure == before

    async def test_embeddings_turned_off_change_nothing(self, world, seen, monkeypatch):
        monkeypatch.setattr(
            "app.services.duplicate_detector.settings.EMBEDDING_MODEL", ""
        )
        article = world.arrives("Five-minute battery is real", "Wire", "new")

        assert await world.process() == 1

        assert world.update_calls() == []
        assert article.update_of_id is None


@pytest.mark.asyncio
class TestUpdate:
    async def test_development_brings_the_story_back_once_as_an_update(
        self, world, seen, client
    ):
        update = world.arrives("Battery factory opens a year early", "Wire", "new")

        assert await world.process() == 1

        assert len(world.update_calls()) == 1
        # The update leads the story and links to what the reader saw
        assert update.update_of_id == seen.id
        assert update.duplicate_of_id is None
        assert seen.duplicate_of_id == update.id
        # Back on Today, once; the earlier article gives way
        paper = await world.paper()
        assert paper.structure["today"] == [update.id]
        assert seen.id not in listed(paper)

        cards = client.get(
            f"/api/newspapers/{paper.id}/articles",
            params={"section": "today"},
            headers=headers_for(world.reader),
        ).json()
        assert [c["id"] for c in cards] == [update.id]
        card = cards[0]
        assert card["update_of_id"] == seen.id
        assert card["update_of"]["id"] == seen.id
        assert card["update_of"]["is_read"] is True
        assert card["update_of"]["earlier"] is True
        sources = {s["id"]: s for s in card["story_sources"]}
        assert sources[seen.id]["earlier"] is True

        # The story's articles: the update leads, the seen one is earlier
        related = client.get(
            f"/api/articles/{update.id}/related", headers=headers_for(world.reader)
        ).json()
        assert related[0]["id"] == update.id
        assert related[0]["leads_story"] is True
        assert related[0]["earlier"] is False
        # The link to what the reader saw is only on the newspaper's card
        assert related[0]["update_of"] is None
        assert related[1]["id"] == seen.id
        assert related[1]["earlier"] is True

    async def test_repeats_of_the_development_stay_hidden(self, world, seen):
        update = world.arrives("Battery factory opens a year early", "Wire", "new")
        await world.process()

        # Not seen yet: joins without a call, the update still leads
        repeat = world.arrives("Early start for battery factory", "Science Weekly")
        await world.process()
        assert len(world.update_calls()) == 1
        assert repeat.update_of_id is None
        paper = await world.paper()
        assert paper.structure["today"] == [update.id]
        assert repeat.id not in listed(paper)

        # Seen: a further repeat costs a call and does not bring it back
        world.read(update)
        before = (await world.paper()).structure
        assert update.id in section_ids(await world.paper())
        again = world.arrives("Battery factory, a year early", "Le Quotidien")
        await world.process()
        assert len(world.update_calls()) == 2
        # The call compares with the newest state of the story
        assert "Battery factory opens a year early" in world.update_calls()[1]
        assert again.update_of_id is None
        assert again.story_id == update.story_id
        assert (await world.paper()).structure == before

    async def test_a_further_development_comes_back_again(self, world, seen):
        first = world.arrives("Battery factory opens a year early", "Wire", "new")
        await world.process()
        world.read(first)
        await world.paper()

        second = world.arrives("Carmaker orders a million batteries", "Wire", "new")
        await world.process()

        assert second.update_of_id == first.id
        paper = await world.paper()
        assert paper.structure["today"] == [second.id]
        assert not {seen.id, first.id} & set(listed(paper))

    async def test_development_in_another_language(self, world, seen):
        update = world.arrives(
            "L'usine de batteries ouvre avec un an d'avance",
            "Le Quotidien",
            "new",
            language="fr",
        )

        await world.process()

        assert "L'usine de batteries" in world.update_calls()[0]
        assert update.language == "fr"
        assert update.update_of_id == seen.id
        assert (await world.paper()).structure["today"] == [update.id]

    async def test_late_rated_development_comes_back(self, world, client):
        """Fetched before the story was seen, rated only later (the AI was
        down): it has the lower id, and still comes back as an update."""
        update = world.arrives("Battery factory opens a year early", "Wire", "new")
        story = world.seen_story()
        world.read(story)
        repeat = world.arrives("Five-minute battery is real", "Science Weekly")
        world.articles[update.title] = (SUBJECT, "en", "repeat")
        world.articles["Five-minute battery is real"] = (SUBJECT, "en", "repeat")
        await world.process()
        assert update.id < story.id < repeat.id

        # The reader sees the story again; the late article is rated now
        update.summary = None
        update.title_embedding = None
        update.duplicate_of_id = None
        update.is_duplicate = False
        world.db.commit()
        world.articles[update.title] = (SUBJECT, "en", "new")
        await world.process()

        assert update.update_of_id == repeat.id
        paper = await world.paper()
        assert paper.structure["today"] == [update.id]
        card = client.get(
            f"/api/newspapers/{paper.id}/articles",
            params={"section": "today"},
            headers=headers_for(world.reader),
        ).json()[0]
        # The link names the article the reader saw, not the newest earlier one
        assert card["update_of"]["id"] == story.id
        earlier = {s["id"] for s in card["story_sources"] if s["earlier"]}
        assert earlier == {story.id, repeat.id}

    async def test_dismissed_story_comes_back_not_dismissed(self, world):
        story = world.seen_story()
        story.is_dismissed = True
        world.db.commit()
        update = world.arrives("Battery factory opens a year early", "Wire", "new")

        await world.process()

        assert update.update_of_id == story.id
        assert update.is_dismissed is False
        assert story.is_dismissed is True
        assert (await world.paper()).structure["today"] == [update.id]

    async def test_story_seen_days_ago_still_counts(self, world):
        story = world.seen_story(
            created_at=utcnow() - timedelta(days=STORY_WINDOW_DAYS - 1)
        )
        story.newspaper_appearances = {"2026-12-26": "today"}
        world.read(story)
        update = world.arrives("Battery factory opens a year early", "Wire", "new")

        await world.process()

        assert update.update_of_id == story.id
        assert (await world.paper()).structure["today"] == [update.id]


class TestVerdict:
    @pytest.mark.parametrize(
        ("content", "expected"),
        [
            ('{"verdict": "new"}', True),
            ('```json\n{"verdict": "New"}\n```', True),
            ('{"verdict": "update"}', True),
            ('{"verdict": "repeat"}', False),
            ('{"verdict": "unsure"}', False),
            ('{"answer": "new"}', False),
            ('["new"]', False),
            ("new", False),
            (None, False),
        ],
    )
    def test_only_a_clear_new_is_an_update(self, content, expected):
        assert is_update(content) is expected
