"""
Factory functions for the OpenAI-compatible API clients.

Chat and embeddings can use different providers, because not every
OpenAI-compatible provider offers an embeddings API.
"""

from openai import AsyncOpenAI

from app.core.config import settings

# Always passed explicitly: the SDK would otherwise read OPENAI_BASE_URL from the
# environment itself and break when the variable is set but empty.
DEFAULT_BASE_URL = "https://api.openai.com/v1"


def create_chat_client() -> AsyncOpenAI:
    """Create the client for chat completions."""
    return AsyncOpenAI(
        api_key=settings.OPENAI_API_KEY,
        base_url=settings.OPENAI_BASE_URL or DEFAULT_BASE_URL,
    )


def create_embedding_client() -> AsyncOpenAI:
    """Create the client for embeddings; unset values fall back to the chat provider."""
    return AsyncOpenAI(
        api_key=settings.EMBEDDING_API_KEY or settings.OPENAI_API_KEY,
        base_url=settings.EMBEDDING_BASE_URL
        or settings.OPENAI_BASE_URL
        or DEFAULT_BASE_URL,
    )
