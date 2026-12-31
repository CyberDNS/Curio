"""Stories: one subject, one story, whatever the source or the language.

Articles about the same subject form one story per reader. The newspaper
lists the story's lead with its other sources under it; opening any of them,
or dismissing the story, takes the whole story off the next front page.
"""

import importlib.util
import itertools
import json
import math
import re
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import pytest
from sqlalchemy import create_engine, text

from app.core.auth import create_access_token
from app.core.clock import utcnow
from app.models.article import Article
from app.models.category import Category
from app.models.feed import Feed
from app.models.settings import UserSettings
from app.models.user import User
from app.services import llm_processor
from app.services.duplicate_detector import DuplicateDetector
from app.services.llm_processor import LLMProcessor
from app.services.newspaper_generator import NewspaperGenerator
from app.services.rate_limiter import TokenBucketRateLimiter
from app.services.stories import language_code, pick_lead, subject_line

# --- helpers -----------------------------------------------------------------

LINKS = itertools.count(1)
WORD = re.compile(r"[a-zà-ÿ]+")


def bag_of_words(input: str) -> list[float]:
    """A stand-in embedding: texts sharing words point the same way."""
    vocabulary = sorted(
        {
            "battery",
            "plant",
            "opens",
            "lyon",
            "maker",
            "storage",
            "usine",
            "batteries",
            "ouvre",
            "fabricant",
            "election",
            "council",
            "vote",
            "budget",
            "summary",
        }
    )
    words = WORD.findall(input.lower())
    vector = [float(words.count(w)) for w in vocabulary]
    # A small part every text has, so no vector is all zeros
    return [*vector, 0.1]


def cosine(a, b) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    return dot / (math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b)))


def headers_for(user: User) -> dict:
    return {"Authorization": f"Bearer {create_access_token(data={'sub': user.id})}"}


def make_user(db, n: int) -> User:
    user = User(email=f"reader{n}@example.com", sub=f"reader-{n}", name=f"Reader {n}")
    db.add(user)
    db.commit()
    return user


def make_feed(db, user, source: str) -> Feed:
    feed = Feed(
        user_id=user.id,
        url=f"https://{source.lower().replace(' ', '')}.example/rss",
        title=source,
        source_title=source,
    )
    db.add(feed)
    db.commit()
    return feed


def make_category(db, user, slug="science") -> Category:
    category = Category(user_id=user.id, name=slug.title(), slug=slug)
    db.add(category)
    db.commit()
    return category


def make_article(db, user, feed, category, name, score=0.8, **fields) -> Article:
    fields.setdefault("summary", "Summary")
    article = Article(
        user_id=user.id,
        feed_id=feed.id if feed else None,
        category_id=category.id if category else None,
        title=name,
        link=f"https://example.com/{next(LINKS)}",
        published_date=utcnow(),
        created_at=utcnow(),
        relevance_score=score,
        **fields,
    )
    db.add(article)
    db.commit()
    return article


def join(db, root: Article, *members: Article) -> None:
    for member in members:
        member.is_duplicate = True
        member.duplicate_of_id = root.id
    db.commit()


def set_story_language(db, user, value: str) -> None:
    db.add(UserSettings(user_id=user.id, key="story_language", value=value))
    db.commit()


async def generate(db, user):
    return await NewspaperGenerator(db).generate_newspaper_for_user(user.id)


def section_ids(paper) -> set[int]:
    return {i for ids in paper.structure["categories"].values() for i in ids}


@pytest.fixture
def reader(db_session):
    return make_user(db_session, 1)


@pytest.fixture
def other_reader(db_session):
    return make_user(db_session, 2)


@pytest.fixture(autouse=True)
def token_limit(monkeypatch):
    monkeypatch.setattr(
        llm_processor, "_shared_rate_limiter", TokenBucketRateLimiter(10_000_000)
    )


# --- the AI's answer ---------------------------------------------------------


class TestAnswer:
    @pytest.mark.parametrize(
        ("value", "code"),
        [("fr", "fr"), ("FR", "fr"), ("fr-BE", "fr"), ("en_US", "en"), ("", None)],
    )
    def test_language_code(self, value, code):
        assert language_code(value) == code

    @pytest.mark.parametrize("value", [None, 12, "French!", "a b"])
    def test_unusable_language_is_none(self, value):
        assert language_code(value) is None

    def test_subject_line_is_one_short_line(self):
        assert subject_line("  Battery plant\n opens  ") == "Battery plant opens"
        assert len(subject_line("x" * 1000)) == 300
        assert subject_line(None) is None
        assert subject_line("   ") is None


# --- joining a story ---------------------------------------------------------


@pytest.mark.asyncio
class TestCrossLanguage:
    async def test_french_and_english_article_form_one_story(self, db_session, reader):
        science = make_category(db_session, reader)
        english_feed = make_feed(db_session, reader, "Science Weekly")
        french_feed = make_feed(db_session, reader, "Le Quotidien")
        english = make_article(
            db_session,
            reader,
            english_feed,
            None,
            "Storage maker opens battery plant",
            summary=None,
        )
        french = make_article(
            db_session,
            reader,
            french_feed,
            None,
            "Un fabricant ouvre une usine de batteries",
            summary=None,
        )

        def answer(**kwargs):
            prompt = kwargs["messages"][1]["content"]
            is_french = "fabricant" in prompt
            content = {
                "title": "Titre" if is_french else "Headline",
                "summary": "Résumé" if is_french else "Summary",
                "category_id": science.id,
                "relevance_score": 0.8,
                "language": "fr" if is_french else "en",
                "subject_en": (
                    "Storage maker opens battery plant in Lyon"
                    if is_french
                    else "Battery maker opens storage plant in Lyon"
                ),
            }
            return Mock(
                choices=[Mock(message=Mock(content=json.dumps(content)))],
                usage=None,
            )

        embedded: list[str] = []

        async def embed(model, input):
            embedded.append(input)
            return Mock(data=[Mock(embedding=bag_of_words(input))])

        # The titles alone do not match, the English lines do
        assert cosine(bag_of_words(english.title), bag_of_words(french.title)) < 0.5

        processor = LLMProcessor(db_session)
        with (
            patch.object(
                processor.client.chat.completions,
                "create",
                AsyncMock(side_effect=answer),
            ),
            patch.object(
                processor.duplicate_detector.client.embeddings,
                "create",
                side_effect=embed,
            ),
        ):
            assert await processor.process_articles() == 2

        # The prompt asks for both; still one call per article
        db_session.refresh(english)
        db_session.refresh(french)
        assert (english.language, french.language) == ("en", "fr")
        assert all(text.endswith("in Lyon") for text in embedded)
        assert english.story_id == french.story_id

        # One story on the newspaper, the other version listed under it
        paper = await generate(db_session, reader)
        listed = paper.structure["today"] + list(section_ids(paper))
        assert len(listed) == 1

    async def test_prompt_asks_for_language_and_english_subject(
        self, db_session, reader
    ):
        feed = make_feed(db_session, reader, "Science Weekly")
        make_article(db_session, reader, feed, None, "Anything", summary=None)
        create = AsyncMock(
            return_value=Mock(
                choices=[
                    Mock(
                        message=Mock(
                            content=json.dumps(
                                {"title": "T", "summary": "S", "relevance_score": 0.5}
                            )
                        )
                    )
                ],
                usage=None,
            )
        )
        processor = LLMProcessor(db_session)
        with (
            patch.object(processor.client.chat.completions, "create", create),
            patch.object(
                processor.duplicate_detector,
                "process_article_for_duplicates",
                AsyncMock(return_value=None),
            ),
        ):
            assert await processor.process_articles() == 1

        assert create.await_count == 1
        system_prompt = create.await_args.kwargs["messages"][0]["content"]
        assert '"language"' in system_prompt
        assert '"subject_en"' in system_prompt
        # An answer without them leaves them empty
        article = db_session.query(Article).one()
        assert (article.language, article.subject_en) == (None, None)


@pytest.mark.asyncio
class TestDetection:
    async def detect(self, db_session, article):
        detector = DuplicateDetector(db_session)
        detector.embedding_model = "test-model"
        with patch.object(
            detector.client.embeddings,
            "create",
            AsyncMock(
                side_effect=lambda model, input: Mock(
                    data=[Mock(embedding=bag_of_words(input))]
                )
            ),
        ):
            return await detector.process_article_for_duplicates(article)

    async def test_articles_without_language_or_subject_still_group(
        self, db_session, reader
    ):
        """Articles processed before stories had an English line group on
        their title and summary, as before."""
        feed = make_feed(db_session, reader, "Science Weekly")
        other = make_feed(db_session, reader, "Daily Planet")
        first = make_article(
            db_session, reader, feed, None, "Battery plant opens", summary="Lyon"
        )
        second = make_article(
            db_session, reader, other, None, "Battery plant opens", summary="Lyon"
        )
        await self.detect(db_session, first)
        await self.detect(db_session, second)

        assert first.story_id == second.story_id
        assert first.language is None and second.language is None

    async def test_unrelated_articles_stay_apart(self, db_session, reader):
        feed = make_feed(db_session, reader, "Science Weekly")
        first = make_article(db_session, reader, feed, None, "Battery plant opens")
        second = make_article(db_session, reader, feed, None, "Council budget vote")
        await self.detect(db_session, first)
        assert await self.detect(db_session, second) is None
        assert first.story_id != second.story_id

    async def test_matching_a_member_joins_the_story_flat(self, db_session, reader):
        """A new article that matches a member of a story joins that story;
        every member points straight at the root, never at another member."""
        feed = make_feed(db_session, reader, "Science Weekly")
        root = make_article(
            db_session, reader, feed, None, "Battery plant opens", score=0.9
        )
        member = make_article(db_session, reader, feed, None, "Battery plant opens")
        join(db_session, root, member)
        root.title_embedding = json.dumps(bag_of_words("council budget"))
        member.title_embedding = json.dumps(bag_of_words("battery plant opens"))
        db_session.commit()

        newcomer = make_article(
            db_session, reader, feed, None, "Battery plant opens", score=0.95
        )
        await self.detect(db_session, newcomer)

        story = [root, member, newcomer]
        for a in story:
            db_session.refresh(a)
        assert len({a.story_id for a in story}) == 1
        roots = [a for a in story if not a.is_duplicate]
        assert len(roots) == 1
        assert all(a.duplicate_of_id == roots[0].id for a in story if a is not roots[0])

    async def test_article_joining_a_dismissed_story_stays_dismissed(
        self, db_session, reader
    ):
        feed = make_feed(db_session, reader, "Science Weekly")
        first = make_article(db_session, reader, feed, None, "Battery plant opens")
        await self.detect(db_session, first)
        first.is_dismissed = True
        db_session.commit()

        late = make_article(db_session, reader, feed, None, "Battery plant opens")
        await self.detect(db_session, late)
        assert late.story_id == first.story_id
        assert late.is_dismissed is True

    async def test_another_users_article_never_joins(
        self, db_session, reader, other_reader
    ):
        """Both follow the same feed: each gets their own copy and own story."""
        mine = make_article(
            db_session,
            reader,
            make_feed(db_session, reader, "Science Weekly"),
            None,
            "Battery plant opens",
        )
        theirs = make_article(
            db_session,
            other_reader,
            make_feed(db_session, other_reader, "Science Weekly"),
            None,
            "Battery plant opens",
        )
        await self.detect(db_session, mine)
        assert await self.detect(db_session, theirs) is None
        assert mine.duplicate_of_id is None and theirs.duplicate_of_id is None

    async def test_embeddings_turned_off_groups_nothing(self, db_session, reader):
        feed = make_feed(db_session, reader, "Science Weekly")
        first = make_article(db_session, reader, feed, None, "Battery plant opens")
        detector = DuplicateDetector(db_session)
        detector.embedding_model = ""
        assert await detector.process_article_for_duplicates(first) is None
        assert first.title_embedding is None


# --- the lead ----------------------------------------------------------------


class TestLead:
    def test_story_language_picks_the_lead(self, db_session, reader):
        feed = make_feed(db_session, reader, "Science Weekly")
        english = make_article(
            db_session, reader, feed, None, "en", score=0.9, language="en"
        )
        french = make_article(
            db_session, reader, feed, None, "fr", score=0.7, language="fr"
        )
        # No preference: the most relevant article leads
        assert pick_lead([english, french]) is english
        assert pick_lead([english, french], "fr") is french
        # No version in that language: the usual rule
        assert pick_lead([english, french], "de") is english

    @pytest.mark.asyncio
    async def test_newspaper_follows_the_story_language_setting(
        self, db_session, reader
    ):
        science = make_category(db_session, reader)
        feed = make_feed(db_session, reader, "Science Weekly")
        english = make_article(
            db_session, reader, feed, science, "en", score=0.9, language="en"
        )
        french = make_article(
            db_session, reader, feed, science, "fr", score=0.7, language="fr"
        )
        join(db_session, english, french)

        paper = await generate(db_session, reader)
        assert paper.structure["today"] == [english.id]

        set_story_language(db_session, reader, "fr")
        paper = await generate(db_session, reader)
        assert paper.structure["today"] == [french.id]
        assert english.id not in section_ids(paper)


# --- the newspaper -----------------------------------------------------------


@pytest.fixture
def battery(db_session, reader):
    """One story of two sources, plus one article on another subject."""
    science = make_category(db_session, reader)
    weekly = make_feed(db_session, reader, "Science Weekly")
    planet = make_feed(db_session, reader, "Daily Planet")
    lead = make_article(
        db_session, reader, weekly, science, "battery", score=0.9, language="en"
    )
    other = make_article(
        db_session, reader, planet, science, "batterie", score=0.7, language="fr"
    )
    join(db_session, lead, other)
    budget = make_article(db_session, reader, weekly, science, "budget", score=0.8)
    return lead, other, budget


@pytest.mark.asyncio
class TestNewspaper:
    async def test_story_lists_its_other_sources_once(
        self, client, db_session, reader, battery
    ):
        lead, other, budget = battery
        paper = await generate(db_session, reader)
        assert set(paper.structure["today"]) == {lead.id, budget.id}
        assert other.id not in section_ids(paper)

        today = client.get(
            f"/api/newspapers/{paper.id}/articles",
            params={"section": "today"},
            headers=headers_for(reader),
        ).json()
        by_id = {a["id"]: a for a in today}
        assert set(by_id) == {lead.id, budget.id}
        sources = by_id[lead.id]["story_sources"]
        assert [(s["id"], s["feed_source_title"], s["language"]) for s in sources] == [
            (other.id, "Daily Planet", "fr")
        ]
        assert sources[0]["link"] == other.link
        assert sources[0]["source_name"] == "Daily Planet"
        assert by_id[budget.id]["story_sources"] == []

    async def test_story_sources_carry_their_picture(
        self, client, db_session, reader, battery
    ):
        lead, other, _ = battery
        other.image_urls = ["/media/planet.jpg", "/media/planet-2.jpg"]
        db_session.commit()
        paper = await generate(db_session, reader)

        today = client.get(
            f"/api/newspapers/{paper.id}/articles",
            params={"section": "today"},
            headers=headers_for(reader),
        ).json()
        source = next(a for a in today if a["id"] == lead.id)["story_sources"][0]
        assert source["image_url"] == "/media/planet.jpg"
        assert "image_urls" not in source

    @pytest.mark.parametrize("opened", ["lead", "other"])
    async def test_opening_any_article_takes_the_story_off_today(
        self, client, db_session, reader, battery, opened
    ):
        lead, other, _ = battery
        await generate(db_session, reader)
        clicked = lead if opened == "lead" else other
        client.put(
            f"/api/articles/{clicked.id}",
            json={"is_read": True},
            headers=headers_for(reader),
        )

        paper = await generate(db_session, reader)
        assert lead.id not in paper.structure["today"]
        assert other.id not in paper.structure["today"]
        # It stays findable in its section, once
        assert lead.id in paper.structure["categories"]["science"]
        assert other.id not in section_ids(paper)

    async def test_dismissing_the_lead_dismisses_the_whole_story(
        self, client, db_session, reader, battery
    ):
        lead, other, _ = battery
        await generate(db_session, reader)
        response = client.put(
            f"/api/articles/{lead.id}",
            json={"is_dismissed": True},
            headers=headers_for(reader),
        )
        assert response.status_code == 200
        db_session.refresh(other)
        assert other.is_dismissed is True

        paper = await generate(db_session, reader)
        assert lead.id not in paper.structure["today"]
        assert lead.id in paper.structure["categories"]["science"]

        # Undo brings the whole story back
        client.put(
            f"/api/articles/{lead.id}",
            json={"is_dismissed": False},
            headers=headers_for(reader),
        )
        db_session.refresh(other)
        assert other.is_dismissed is False

    async def test_article_joining_an_opened_story_does_not_come_back(
        self, db_session, reader, battery
    ):
        lead, other, _ = battery
        await generate(db_session, reader)
        lead.is_read = True
        db_session.commit()
        late = make_article(
            db_session,
            reader,
            make_feed(db_session, reader, "Late News"),
            lead.category,
            "late battery",
            score=0.95,
        )
        join(db_session, lead, late)

        paper = await generate(db_session, reader)
        assert not {lead.id, other.id, late.id} & set(paper.structure["today"])
        story_in_section = {lead.id, other.id, late.id} & section_ids(paper)
        assert len(story_in_section) == 1

    async def test_seen_stories_move_to_their_section_once(
        self, client, db_session, reader, battery
    ):
        lead, other, budget = battery
        await generate(db_session, reader)
        client.post(
            "/api/articles/mark-shown",
            json={"article_ids": [lead.id, budget.id]},
            headers=headers_for(reader),
        )
        paper = await generate(db_session, reader)
        assert paper.structure["today"] == []
        assert sorted(section_ids(paper)) == sorted([lead.id, budget.id])

    async def test_lead_change_keeps_the_story_once(self, db_session, reader, battery):
        """A better article joining a story already in the edition does not
        take its lead (the page holds still); the story still shows once."""
        lead, other, _ = battery
        await generate(db_session, reader)
        better = make_article(
            db_session,
            reader,
            make_feed(db_session, reader, "Late News"),
            lead.category,
            "better battery",
            score=0.99,
        )
        join(db_session, lead, better)

        paper = await generate(db_session, reader)
        listed = paper.structure["today"] + list(section_ids(paper))
        assert len({lead.id, other.id, better.id} & set(listed)) == 1
        assert lead.id in paper.structure["today"]

    async def test_all_page_lists_every_article(
        self, client, db_session, reader, battery
    ):
        lead, other, budget = battery
        lead.is_read = True
        db_session.commit()
        listed = client.get("/api/articles/", headers=headers_for(reader)).json()
        assert {a["id"] for a in listed} == {lead.id, other.id, budget.id}
        unread = client.get(
            "/api/articles/", params={"unread_only": True}, headers=headers_for(reader)
        ).json()
        assert {a["id"] for a in unread} == {other.id, budget.id}
        related = client.get(
            f"/api/articles/{lead.id}/related", headers=headers_for(reader)
        ).json()
        # The lead is listed first and marked, also when asked from the lead
        assert [(a["id"], a["leads_story"]) for a in related] == [
            (lead.id, True),
            (other.id, False),
        ]

    async def test_another_users_article_is_never_a_source(
        self, client, db_session, reader, other_reader, battery
    ):
        """Even a link to another reader's story (which detection never makes)
        does not show their article in this reader's story."""
        lead, other, _ = battery
        theirs = make_article(
            db_session,
            other_reader,
            make_feed(db_session, other_reader, "Science Weekly"),
            None,
            "their battery",
            score=0.99,
        )
        join(db_session, lead, theirs)

        paper = await generate(db_session, reader)
        assert theirs.id not in paper.structure["today"]
        today = client.get(
            f"/api/newspapers/{paper.id}/articles",
            params={"section": "today"},
            headers=headers_for(reader),
        ).json()
        sources = [s["id"] for a in today for s in a["story_sources"]]
        assert sources == [other.id]

        # Nor does dismissing touch the other reader's article
        client.put(
            f"/api/articles/{lead.id}",
            json={"is_dismissed": True},
            headers=headers_for(reader),
        )
        db_session.refresh(theirs)
        assert theirs.is_dismissed is False


# --- importance ----------------------------------------------------------------


def covered_by(db, user, category, name, score, sources: int) -> Article:
    """A story of ``sources`` articles, each from a source of its own."""
    lead = make_article(
        db, user, make_feed(db, user, f"{name} 0"), category, name, score=score
    )
    others = [
        make_article(
            db, user, make_feed(db, user, f"{name} {i}"), category, name, score=score
        )
        for i in range(1, sources)
    ]
    join(db, lead, *others)
    return lead


@pytest.mark.asyncio
class TestImportance:
    async def test_equal_rating_more_sources_lead_today(self, db_session, reader):
        science = make_category(db_session, reader)
        # Created first, so they would come first if sources did not count
        singles = [
            make_article(
                db_session,
                reader,
                make_feed(db_session, reader, f"Single {i}"),
                science,
                f"single {i}",
                score=0.65,
            )
            for i in range(3)
        ]
        wide = covered_by(db_session, reader, science, "wide", 0.65, sources=3)

        paper = await generate(db_session, reader)
        # A category with a best rating under 0.7 gets three places on Today
        today = paper.structure["today"]
        assert len(today) == 3
        assert today[0] == wide.id
        assert paper.structure["categories"]["science"] == [singles[2].id]

    async def test_equal_rating_more_sources_first_in_section(self, db_session, reader):
        science = make_category(db_session, reader)
        for i in range(3):
            make_article(db_session, reader, None, science, f"top {i}", score=0.69)
        single = make_article(
            db_session,
            reader,
            make_feed(db_session, reader, "Single"),
            science,
            "single",
            score=0.65,
        )
        wide = covered_by(db_session, reader, science, "wide", 0.65, sources=3)

        paper = await generate(db_session, reader)
        assert paper.structure["categories"]["science"] == [wide.id, single.id]

    async def test_sources_never_beat_a_clearly_higher_rating(self, db_session, reader):
        science = make_category(db_session, reader)
        wide = covered_by(db_session, reader, science, "wide", 0.8, sources=6)
        strong = make_article(db_session, reader, None, science, "strong", score=0.85)

        paper = await generate(db_session, reader)
        assert paper.structure["today"] == [strong.id, wide.id]

    async def test_down_voted_subject_stays_out_however_widely_covered(
        self, db_session, reader
    ):
        science = make_category(db_session, reader)
        wide = covered_by(db_session, reader, science, "wide", 0.9, sources=5)
        for article in db_session.query(Article).filter(Article.user_id == reader.id):
            article.adjusted_relevance_score = 0.59
        db_session.commit()
        kept = make_article(db_session, reader, None, science, "kept", score=0.6)

        paper = await generate(db_session, reader)
        assert paper.structure["today"] == [kept.id]
        assert wide.id not in section_ids(paper)

    async def test_adjusted_rating_of_zero_counts(self, db_session, reader):
        science = make_category(db_session, reader)
        gone = make_article(
            db_session,
            reader,
            None,
            science,
            "gone",
            score=0.9,
            adjusted_relevance_score=0.0,
        )
        kept = make_article(db_session, reader, None, science, "kept", score=0.7)

        paper = await generate(db_session, reader)
        assert paper.structure["today"] == [kept.id]
        assert gone.id not in section_ids(paper)

    async def test_edition_tells_the_number_of_sources(
        self, client, db_session, reader, battery
    ):
        lead, _, budget = battery
        # A second article of a source already in the story is no new source
        again = make_article(
            db_session,
            reader,
            lead.feed,
            lead.category,
            "battery again",
            score=0.7,
        )
        join(db_session, lead, again)

        paper = await generate(db_session, reader)
        assert paper.structure["today"] == [lead.id, budget.id]
        today = client.get(
            f"/api/newspapers/{paper.id}/articles",
            params={"section": "today"},
            headers=headers_for(reader),
        ).json()
        assert [(a["id"], a["source_count"]) for a in today] == [
            (lead.id, 2),
            (budget.id, 1),
        ]


# --- migration ---------------------------------------------------------------


def load_migration():
    path = next(Path(__file__).parent.parent.glob("alembic/versions/*_stories.py"))
    spec = importlib.util.spec_from_file_location("stories", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_migration_flattens_duplicate_chains(tmp_path):
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    engine = create_engine(f"sqlite:///{tmp_path / 'curio.db'}")
    with engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE articles (id INTEGER PRIMARY KEY, "
                "is_duplicate BOOLEAN, duplicate_of_id INTEGER)"
            )
        )
        rows = [
            (1, False, None),  # root
            (2, True, 1),
            (3, False, 2),  # 2 was its root, then 2 joined 1: a chain
            (4, True, 3),  # a chain of three
            (5, True, 5),  # points at itself
            (6, True, None),  # its root is gone
            (7, True, 8),  # a loop
            (8, True, 7),
            (9, False, None),  # alone
        ]
        for row in rows:
            conn.execute(
                text("INSERT INTO articles VALUES (:a, :b, :c)"),
                dict(zip("abc", row, strict=True)),
            )

        with Operations.context(MigrationContext.configure(conn)):
            load_migration().upgrade()

        result = conn.execute(
            text("SELECT id, is_duplicate, duplicate_of_id FROM articles ORDER BY id")
        ).all()
        columns = {c[1] for c in conn.execute(text("PRAGMA table_info(articles)"))}
    engine.dispose()

    assert [tuple(r) for r in result] == [
        (1, 0, None),
        (2, 1, 1),
        (3, 1, 1),
        (4, 1, 1),
        (5, 0, None),
        (6, 0, None),
        (7, 0, None),
        (8, 0, None),
        (9, 0, None),
    ]
    assert {"language", "subject_en"} <= columns
