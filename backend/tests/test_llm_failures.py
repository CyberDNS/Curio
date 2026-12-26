"""What happens to articles when the model fails or answers badly."""

import json
from unittest.mock import AsyncMock, Mock, patch

import pytest

from app.services.llm_processor import LLMProcessor

GOOD = {"title": "T", "summary": "S", "category_id": None, "relevance_score": 0.8}


@pytest.fixture
def article(db_session, test_article):
    test_article.summary = None
    test_article.relevance_score = 0.0
    db_session.commit()
    return test_article


async def process(db_session, **create):
    processor = LLMProcessor(db_session)
    with (
        patch.object(processor.client.chat.completions, "create", AsyncMock(**create)),
        patch.object(
            processor.duplicate_detector,
            "process_article_for_duplicates",
            return_value=None,
        ),
    ):
        return await processor.process_articles()


def answer(content):
    return Mock(choices=[Mock(message=Mock(content=content))], usage=None)


@pytest.mark.parametrize(
    "create",
    [
        {"side_effect": RuntimeError("model has been deprecated")},
        {"return_value": answer("not json")},
        {"return_value": answer("{}")},
    ],
)
async def test_failed_article_stays_unprocessed(db_session, article, create):
    assert await process(db_session, **create) == 0
    db_session.refresh(article)
    assert article.summary is None


async def test_json_in_a_code_block(db_session, article):
    content = f"```json\n{json.dumps(GOOD)}\n```"
    assert await process(db_session, return_value=answer(content)) == 1
    assert article.summary == "S"


async def test_unknown_category_is_ignored(db_session, article, test_category):
    article.category_id = None
    db_session.commit()
    content = json.dumps(GOOD | {"category_id": 9999})
    assert await process(db_session, return_value=answer(content)) == 1
    assert article.category_id is None
