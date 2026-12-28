"""What Curio learned about a reader is listed per reader and can be corrected."""

import json
from datetime import timedelta
from unittest.mock import patch

import pytest

from app.core.clock import utcnow
from app.models.article import Article
from app.models.article_open import ArticleOpen
from app.models.source_preference_reset import SourcePreferenceReset
from app.services.downvote_handler import DownvoteHandler
from app.services.duplicate_detector import DuplicateDetector
from app.services.source_preference import source_preferences
from app.services.subject_learning import OpenBoost
from app.services.users import delete_user
from tests.test_source_preference import Reader, headers_for

ROCKETS = [1.0, 0.0, 0.0]
ROCKETS_AGAIN = [0.99, 0.12, 0.0]
GARDENS = [0.0, 1.0, 0.0]


def embedded(vector: list[float]) -> str:
    return json.dumps(vector)


@pytest.fixture
def anna(db_session):
    return Reader(db_session, 1)


@pytest.fixture
def ben(db_session):
    return Reader(db_session, 2)


@pytest.fixture
def no_ai():
    """Fails the test if anything makes an AI client"""
    with patch(
        "app.services.downvote_handler.create_chat_client",
        side_effect=AssertionError("no AI call expected"),
    ) as factory:
        yield factory


def downvote(reader: Reader, vector, title="Rocket launch", when=None) -> Article:
    article = reader.article(
        reader.alpha,
        user_vote=-1,
        vote_updated_at=when or utcnow(),
        title_embedding=embedded(vector),
    )
    article.title = title
    reader.db.commit()
    return article


def scored(reader: Reader, vector, score=0.8) -> Article:
    """A new article, scored against the reader's down-votes as processing does"""
    article = reader.article(reader.beta, score=score, title_embedding=embedded(vector))
    DownvoteHandler(reader.db, reader.id).apply_downvote_penalty(article)
    reader.db.commit()
    return article


def learned(client, reader: Reader) -> dict:
    response = client.get("/api/learned", headers=headers_for(reader.user))
    assert response.status_code == 200
    return response.json()


class TestSubjects:
    def test_lists_the_readers_downvotes_newest_first(self, client, anna):
        old = downvote(anna, GARDENS, "Garden show", utcnow() - timedelta(days=2))
        new = downvote(anna, ROCKETS, "Rocket launch")
        new.llm_title = "A rocket was launched"
        anna.db.commit()
        scored(anna, ROCKETS_AGAIN)

        subjects = learned(client, anna)["subjects"]

        assert [s["article_id"] for s in subjects] == [new.id, old.id]
        assert subjects[0]["title"] == "A rocket was launched"
        assert subjects[0]["source"] == "Alpha"
        assert (
            subjects[0]["downvoted_at"].endswith("Z")
            or "+00:00" in (subjects[0]["downvoted_at"])
        )
        assert subjects[0]["held_back"] == 1
        assert subjects[1]["held_back"] == 0

    def test_removing_a_subject_restores_the_matching_articles(
        self, client, anna, no_ai
    ):
        vote = downvote(anna, ROCKETS)
        article = scored(anna, ROCKETS_AGAIN)
        unrelated = scored(anna, GARDENS, score=0.6)
        assert article.adjusted_relevance_score < 0.8
        assert article.score_adjustment_reason
        assert unrelated.score_adjustment_reason is None

        response = client.delete(
            f"/api/learned/subjects/{vote.id}", headers=headers_for(anna.user)
        )

        assert response.status_code == 200
        anna.db.refresh(article)
        anna.db.refresh(vote)
        assert vote.user_vote == 0
        assert article.adjusted_relevance_score == pytest.approx(0.8)
        assert article.score_adjustment_reason is None
        assert learned(client, anna)["subjects"] == []
        no_ai.assert_not_called()

    def test_another_matching_downvote_keeps_the_penalty_and_names_itself(
        self, client, anna, no_ai
    ):
        first = downvote(anna, ROCKETS, "First rocket")
        downvote(anna, ROCKETS_AGAIN, "Second rocket")
        article = scored(anna, [0.995, 0.06, 0.0])

        client.delete(
            f"/api/learned/subjects/{first.id}", headers=headers_for(anna.user)
        )

        anna.db.refresh(article)
        assert article.adjusted_relevance_score < 0.8
        assert "Second rocket" in article.score_adjustment_reason
        no_ai.assert_not_called()

    def test_turning_a_downvote_off_in_the_article_restores_too(
        self, client, anna, no_ai
    ):
        vote = downvote(anna, ROCKETS)
        article = scored(anna, ROCKETS_AGAIN)

        response = client.post(
            f"/api/articles/{vote.id}/downvote", headers=headers_for(anna.user)
        )

        assert response.json()["user_vote"] == 0
        anna.db.refresh(article)
        assert article.adjusted_relevance_score == pytest.approx(0.8)
        assert article.score_adjustment_reason is None
        no_ai.assert_not_called()

    def test_an_article_that_is_not_downvoted_is_no_subject(self, client, anna):
        article = anna.article(anna.alpha)
        response = client.delete(
            f"/api/learned/subjects/{article.id}", headers=headers_for(anna.user)
        )
        assert response.status_code == 404


class TestSources:
    def test_lists_preferred_and_put_lower_sources(self, client, anna):
        anna.opened(anna.beta, 4)
        anna.downvoted(anna.alpha, 3)

        sources = learned(client, anna)["sources"]

        assert sources == [
            {"feed_id": anna.beta.id, "name": "Beta", "level": 2},
            {"feed_id": anna.alpha.id, "name": "Alpha", "level": -1},
        ]

    @pytest.mark.asyncio
    async def test_reset_makes_a_source_neutral_and_the_lead_falls_back(
        self, client, anna
    ):
        anna.opened(anna.beta, 3)
        alpha = anna.article(anna.alpha, score=0.9)
        beta = anna.article(anna.beta, score=0.7)
        detector = DuplicateDetector(anna.db)
        assert detector._select_best_original(beta, [(alpha, 0.9)]) is beta

        response = client.delete(
            f"/api/learned/sources/{anna.beta.id}", headers=headers_for(anna.user)
        )

        assert response.status_code == 200
        assert source_preferences(anna.db, anna.id) == {}
        assert learned(client, anna)["sources"] == []
        assert detector._select_best_original(beta, [(alpha, 0.9)]) is alpha
        story = anna.story()
        await anna.newspaper()
        assert anna.lead_of(*story) is story[0]

    def test_opens_after_a_reset_count_again(self, client, anna):
        anna.opened(anna.beta, 3)
        an_hour_ago = utcnow() - timedelta(hours=1)
        anna.db.query(Article).update({"opened_at": an_hour_ago})
        anna.db.commit()
        client.delete(
            f"/api/learned/sources/{anna.beta.id}", headers=headers_for(anna.user)
        )
        # The reset lies a moment in the past by the time of the next opens
        reset = anna.db.query(SourcePreferenceReset).one()
        reset.reset_at = an_hour_ago + timedelta(minutes=1)
        anna.db.commit()

        anna.opened(anna.beta, 2)
        assert source_preferences(anna.db, anna.id) == {anna.beta.id: 1}

    def test_downvotes_before_a_reset_no_longer_count(self, client, anna):
        anna.downvoted(anna.alpha, 4)
        client.delete(
            f"/api/learned/sources/{anna.alpha.id}", headers=headers_for(anna.user)
        )
        assert source_preferences(anna.db, anna.id) == {}

    def test_deleting_a_reset_source_or_its_reader_works(self, client, anna):
        client.delete(
            f"/api/learned/sources/{anna.alpha.id}", headers=headers_for(anna.user)
        )
        client.delete(
            f"/api/learned/sources/{anna.beta.id}", headers=headers_for(anna.user)
        )
        response = client.delete(
            f"/api/feeds/{anna.alpha.id}", headers=headers_for(anna.user)
        )
        assert response.status_code == 200
        assert anna.db.query(SourcePreferenceReset).count() == 1

        delete_user(anna.db, anna.id)
        assert anna.db.query(SourcePreferenceReset).count() == 0


class TestIsolation:
    def test_a_reader_sees_only_their_own(self, client, anna, ben):
        downvote(anna, ROCKETS)
        anna.opened(anna.beta, 3)

        assert learned(client, ben) == {"subjects": [], "opened": [], "sources": []}
        mine = learned(client, anna)
        assert len(mine["subjects"]) == 1
        assert len(mine["sources"]) == 1

    def test_another_readers_subject_and_source_answer_not_found(
        self, client, anna, ben
    ):
        vote = downvote(anna, ROCKETS)
        article = scored(anna, ROCKETS_AGAIN)
        anna.opened(anna.beta, 3)

        subject = client.delete(
            f"/api/learned/subjects/{vote.id}", headers=headers_for(ben.user)
        )
        source = client.delete(
            f"/api/learned/sources/{anna.beta.id}", headers=headers_for(ben.user)
        )

        assert subject.status_code == 404
        assert source.status_code == 404
        anna.db.refresh(vote)
        anna.db.refresh(article)
        assert vote.user_vote == -1
        assert article.score_adjustment_reason
        assert source_preferences(anna.db, anna.id) == {anna.beta.id: 1}
        assert anna.db.query(SourcePreferenceReset).count() == 0

    def test_one_readers_reset_leaves_the_other_reader_alone(self, client, anna, ben):
        anna.opened(anna.beta, 3)
        ben.opened(ben.beta, 3)

        client.delete(
            f"/api/learned/sources/{anna.beta.id}", headers=headers_for(anna.user)
        )

        assert source_preferences(anna.db, anna.id) == {}
        assert source_preferences(ben.db, ben.id) == {ben.beta.id: 1}


def test_rescoring_leaves_articles_raised_for_opened_subjects_alone(
    client, anna, no_ai
):
    vote = downvote(anna, ROCKETS)
    raised = anna.article(
        anna.beta,
        score=0.6,
        title_embedding=embedded(GARDENS),
        adjusted_relevance_score=0.7,
        score_adjustment_reason="You opened 3 articles on a similar subject",
    )

    assert learned(client, anna)["subjects"][0]["held_back"] == 0
    client.delete(f"/api/learned/subjects/{vote.id}", headers=headers_for(anna.user))

    anna.db.refresh(raised)
    assert raised.adjusted_relevance_score == pytest.approx(0.7)
    assert raised.score_adjustment_reason.startswith("You opened")


def opened(reader: Reader, vector, title="Rocket news", ago=timedelta(hours=1)):
    signal = ArticleOpen(
        user_id=reader.id,
        title=title,
        source_name="Alpha",
        embedding=embedded(vector),
        opened_at=utcnow() - ago,
    )
    reader.db.add(signal)
    reader.db.commit()
    return signal


def raised(reader: Reader, vector, score=0.6) -> Article:
    """A new article, scored against the reader's opens as processing does"""
    article = reader.article(reader.beta, score=score, title_embedding=embedded(vector))
    OpenBoost(reader.db, reader.id).apply(article)
    reader.db.commit()
    return article


def remove_opened(client, reader: Reader, ids):
    return client.post(
        "/api/learned/opened/remove",
        json={"open_ids": list(ids)},
        headers=headers_for(reader.user),
    )


class TestOpenedSubjects:
    def test_lists_subjects_opened_more_than_once_most_opened_first(self, client, anna):
        opened(anna, GARDENS, "Garden one", ago=timedelta(days=3))
        opened(anna, GARDENS, "Garden two", ago=timedelta(days=2))
        opened(anna, ROCKETS, "Rocket one", ago=timedelta(days=5))
        opened(anna, ROCKETS_AGAIN, "Rocket two", ago=timedelta(days=4))
        newest = opened(anna, ROCKETS, "Rocket three", ago=timedelta(days=1))
        opened(anna, [0.0, 0.0, 1.0], "Lonely open")

        subjects = learned(client, anna)["opened"]

        assert [s["opens"] for s in subjects] == [3, 2]
        assert subjects[0]["example_titles"] == [
            "Rocket three",
            "Rocket two",
            "Rocket one",
        ]
        assert subjects[0]["sources"] == ["Alpha"]
        assert subjects[0]["last_opened_at"]
        assert newest.id in subjects[0]["open_ids"]
        assert len(subjects[0]["open_ids"]) == 3
        assert "Lonely open" not in str(subjects)

    def test_a_reader_sees_only_their_own_opens(self, client, anna, ben):
        opened(ben, ROCKETS)
        opened(ben, ROCKETS)
        opened(anna, GARDENS)

        assert learned(client, anna)["opened"] == []
        assert len(learned(client, ben)["opened"]) == 1

    def test_opens_past_the_retention_do_not_count(self, client, anna):
        opened(anna, ROCKETS, ago=timedelta(days=1))
        opened(anna, ROCKETS, ago=timedelta(days=4000))

        assert learned(client, anna)["opened"] == []

    def test_removing_forgets_only_that_subjects_opens(self, client, anna, no_ai):
        rockets = [opened(anna, ROCKETS), opened(anna, ROCKETS_AGAIN)]
        gardens = [opened(anna, GARDENS), opened(anna, GARDENS)]
        ids = [s.id for s in rockets]

        response = remove_opened(client, anna, ids)

        assert response.status_code == 200
        left = {o.id for o in anna.db.query(ArticleOpen).all()}
        assert left == {s.id for s in gardens}
        assert len(learned(client, anna)["opened"]) == 1

    def test_removing_someone_elses_open_is_not_found_and_changes_nothing(
        self, client, anna, ben
    ):
        mine = opened(anna, ROCKETS)
        theirs = opened(ben, ROCKETS)

        assert remove_opened(client, anna, [theirs.id]).status_code == 404
        assert remove_opened(client, anna, [mine.id, theirs.id]).status_code == 404
        assert remove_opened(client, anna, [99999]).status_code == 404
        assert remove_opened(client, anna, []).status_code == 422
        assert anna.db.query(ArticleOpen).count() == 2

    def test_a_boosted_article_drops_back_to_its_relevance_score(
        self, client, anna, no_ai
    ):
        signals = [opened(anna, ROCKETS), opened(anna, ROCKETS_AGAIN)]
        article = raised(anna, ROCKETS)
        assert article.adjusted_relevance_score > article.relevance_score
        assert article.score_adjustment_reason.startswith("You opened 2")

        remove_opened(client, anna, [s.id for s in signals])

        anna.db.refresh(article)
        assert article.adjusted_relevance_score == pytest.approx(0.6)
        assert article.score_adjustment_reason is None

    def test_a_partly_supported_article_keeps_a_smaller_boost(
        self, client, anna, no_ai
    ):
        # Two subjects whose opens both raise the new article
        first = opened(anna, ROCKETS)
        second = opened(anna, ROCKETS_AGAIN)
        third = opened(anna, [0.9, 0.3, 0.0])
        article = raised(anna, ROCKETS)
        before = article.adjusted_relevance_score
        assert article.score_adjustment_reason.startswith("You opened 3")

        # Forget one open; two are enough for the minimum, so the boost stays
        # but is worked out from fewer opens
        remove_opened(client, anna, [third.id])

        anna.db.refresh(article)
        assert article.relevance_score < article.adjusted_relevance_score < before
        assert article.score_adjustment_reason.startswith("You opened 2")
        assert {first.id, second.id} <= {o.id for o in anna.db.query(ArticleOpen)}

    def test_penalised_articles_and_downvotes_are_left_alone(self, client, anna, no_ai):
        vote = downvote(anna, GARDENS)
        penalised = scored(anna, GARDENS)
        before = (penalised.adjusted_relevance_score, penalised.score_adjustment_reason)
        assert before[0] < penalised.relevance_score
        signals = [opened(anna, ROCKETS), opened(anna, ROCKETS)]

        remove_opened(client, anna, [s.id for s in signals])

        anna.db.refresh(penalised)
        anna.db.refresh(vote)
        assert (
            penalised.adjusted_relevance_score,
            penalised.score_adjustment_reason,
        ) == before
        assert vote.user_vote == -1


class TestRaisedCount:
    def subject(self, client, reader):
        return learned(client, reader)["opened"]

    def test_counts_the_articles_a_subject_raises(self, client, anna):
        opened(anna, ROCKETS)
        opened(anna, ROCKETS_AGAIN)
        opened(anna, GARDENS, "Garden news")
        opened(anna, GARDENS, "Garden news")
        raised(anna, ROCKETS)
        raised(anna, ROCKETS_AGAIN)
        raised(anna, GARDENS)
        # An article on no learned subject is not raised, so counts nowhere
        raised(anna, [0.0, 0.0, 1.0])

        counts = {
            s["example_titles"][0]: s["raises"] for s in self.subject(client, anna)
        }

        assert sorted(counts.values()) == [1, 2]

    def test_down_voted_and_held_back_articles_are_not_counted(self, client, anna):
        opened(anna, ROCKETS)
        opened(anna, ROCKETS_AGAIN)
        article = raised(anna, ROCKETS)
        voted = raised(anna, ROCKETS)
        voted.user_vote = -1
        penalised = raised(anna, ROCKETS)
        penalised.adjusted_relevance_score = 0.2
        anna.db.commit()

        assert article.adjusted_relevance_score > article.relevance_score
        assert self.subject(client, anna)[0]["raises"] == 1

    def test_removing_drops_the_count_and_the_scores_without_the_ai(
        self, client, anna, no_ai
    ):
        signals = [opened(anna, ROCKETS), opened(anna, ROCKETS_AGAIN)]
        opened(anna, GARDENS)
        opened(anna, GARDENS)
        article = raised(anna, ROCKETS)
        raised(anna, GARDENS)
        assert {s["raises"] for s in self.subject(client, anna)} == {1}

        remove_opened(client, anna, [s.id for s in signals])

        anna.db.refresh(article)
        assert article.adjusted_relevance_score == pytest.approx(0.6)
        left = self.subject(client, anna)
        assert len(left) == 1 and left[0]["raises"] == 1
        no_ai.assert_not_called()

    def test_another_readers_articles_are_never_counted(self, client, anna, ben):
        opened(anna, ROCKETS)
        opened(anna, ROCKETS_AGAIN)
        opened(ben, ROCKETS)
        opened(ben, ROCKETS_AGAIN)
        raised(ben, ROCKETS)
        raised(ben, ROCKETS)

        assert self.subject(client, anna)[0]["raises"] == 0
        assert self.subject(client, ben)[0]["raises"] == 2
