"""Tests for configurable LLM and embedding providers."""

import json
from unittest.mock import patch

import pytest

from app.core.config import settings
from app.services.downvote_handler import DownvoteHandler
from app.services.duplicate_detector import DuplicateDetector
from app.services.llm_client import create_chat_client, create_embedding_client
from app.services.llm_processor import LLMProcessor

OPENAI_URL = "https://api.openai.com/v1/"


@pytest.fixture
def provider(monkeypatch):
    """Set provider settings, starting from a clean default."""

    def configure(**values):
        defaults = {
            "OPENAI_API_KEY": "chat-key",
            "OPENAI_BASE_URL": None,
            "EMBEDDING_BASE_URL": None,
            "EMBEDDING_API_KEY": None,
        }
        for key, value in {**defaults, **values}.items():
            monkeypatch.setattr(settings, key, value)

    configure()
    return configure


@pytest.mark.unit
class TestClients:
    @pytest.mark.parametrize("unset", [None, ""])
    def test_defaults_to_openai(self, provider, monkeypatch, unset):
        # Container templates often pass optional variables as empty strings
        monkeypatch.setenv("OPENAI_BASE_URL", "")
        provider(
            OPENAI_BASE_URL=unset, EMBEDDING_BASE_URL=unset, EMBEDDING_API_KEY=unset
        )

        for client in (create_chat_client(), create_embedding_client()):
            assert str(client.base_url) == OPENAI_URL
            assert client.api_key == "chat-key"

    def test_embeddings_follow_chat_provider(self, provider):
        provider(OPENAI_BASE_URL="https://llm.example/v1")

        for client in (create_chat_client(), create_embedding_client()):
            assert str(client.base_url) == "https://llm.example/v1/"
            assert client.api_key == "chat-key"

    def test_separate_embedding_provider(self, provider):
        provider(
            OPENAI_BASE_URL="https://llm.example/v1",
            EMBEDDING_BASE_URL="https://embed.example/v1",
            EMBEDDING_API_KEY="embed-key",
        )

        chat, embedding = create_chat_client(), create_embedding_client()
        assert str(chat.base_url) == "https://llm.example/v1/"
        assert chat.api_key == "chat-key"
        assert str(embedding.base_url) == "https://embed.example/v1/"
        assert embedding.api_key == "embed-key"

    def test_services_use_configured_provider(self, provider, db_session, test_user):
        provider(
            OPENAI_BASE_URL="https://llm.example/v1",
            EMBEDDING_BASE_URL="https://embed.example/v1",
        )

        processor = LLMProcessor(db_session)
        handler = DownvoteHandler(db_session, test_user.id)
        assert processor.client.base_url.host == "llm.example"
        assert handler.client.base_url.host == "llm.example"
        assert processor.duplicate_detector.client.base_url.host == "embed.example"


@pytest.mark.unit
class TestEmbeddingsOff:
    async def test_no_embedding_request(self, monkeypatch, db_session, test_article):
        monkeypatch.setattr(settings, "EMBEDDING_MODEL", "")
        detector = DuplicateDetector(db_session)

        with patch.object(detector, "generate_embedding") as generate:
            assert await detector.process_article_for_duplicates(test_article) is None

        generate.assert_not_called()
        assert test_article.title_embedding is None


@pytest.mark.unit
class TestChangedEmbeddingModel:
    """Downvoted articles can hold embeddings of a previously used model."""

    @staticmethod
    def _downvote(db_session, articles, embeddings):
        for article, embedding in zip(articles, embeddings, strict=True):
            article.user_vote = -1
            article.title_embedding = json.dumps(embedding)
        db_session.commit()

    def test_only_old_embeddings(self, db_session, test_user, multiple_articles):
        article, *downvoted = multiple_articles[:3]
        self._downvote(db_session, downvoted, [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]])
        article.title_embedding = json.dumps([1.0, 0.0])
        article.relevance_score = 0.9

        handler = DownvoteHandler(db_session, test_user.id)
        assert handler.apply_downvote_penalty(article) is False
        assert article.adjusted_relevance_score == 0.9

    def test_mixed_embeddings(self, db_session, test_user, multiple_articles):
        article, old, new = multiple_articles[:3]
        self._downvote(db_session, [old, new], [[1.0, 0.0, 0.0], [1.0, 0.0]])
        article.title_embedding = json.dumps([1.0, 0.0])
        article.relevance_score = 0.9

        handler = DownvoteHandler(db_session, test_user.id)
        assert handler.rebuild_prototypes() == 2
        similarity, most_similar = handler.find_most_similar_downvote(article)
        assert similarity == pytest.approx(1.0)
        assert most_similar.id == new.id
        assert handler.apply_downvote_penalty(article) is True
        assert article.adjusted_relevance_score < 0.9
