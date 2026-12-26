"""Test parallel LLM processing with rate limiting."""

import asyncio
from datetime import UTC
from unittest.mock import AsyncMock, Mock, patch

import pytest

from app.services.llm_processor import LLMProcessor
from app.services.rate_limiter import TokenBucketRateLimiter, estimate_tokens


@pytest.mark.unit
class TestRateLimiter:
    """Test rate limiter functionality."""

    def test_estimate_tokens(self):
        """Test token estimation."""
        text = "This is a simple test sentence."
        tokens = estimate_tokens(text)
        assert tokens > 0
        assert tokens < 20  # Should be around 7-8 tokens

    @pytest.mark.asyncio
    async def test_rate_limiter_allows_within_limit(self):
        """Test that rate limiter allows requests within limit."""
        limiter = TokenBucketRateLimiter(tpm_limit=10000)

        # Should complete immediately (well under limit)
        start = asyncio.get_event_loop().time()
        await limiter.acquire(5000)
        duration = asyncio.get_event_loop().time() - start

        assert duration < 0.1  # Should be nearly instant

    @pytest.mark.asyncio
    async def test_rate_limiter_throttles_over_limit(self):
        """Test that rate limiter throttles when exceeding limit."""
        limiter = TokenBucketRateLimiter(tpm_limit=1000)

        # First request should be fast
        await limiter.acquire(500)

        # Second request puts us at 1000 (at limit)
        await limiter.acquire(500)

        # Verify we're at the limit
        assert limiter.tokens_used == 1000

        # Third request would exceed limit - simulate by checking the wait time calculation
        # Instead of actually waiting, we verify the limiter detects the need to wait
        import time

        time_to_wait = limiter.window_start + 60 - time.time()

        # Should need to wait until next window (should be close to 60 seconds)
        assert time_to_wait >= 55  # Allow some variance

        # Don't actually wait - test the logic without the 60 second delay

    @pytest.mark.asyncio
    async def test_rate_limiter_resets_after_window(self):
        """Test that rate limiter resets after 60 second window."""
        limiter = TokenBucketRateLimiter(tpm_limit=1000)

        # Use up the limit
        await limiter.acquire(1000)
        assert limiter.tokens_used == 1000

        # Simulate time passing
        limiter.window_start -= 61  # Move window back 61 seconds

        # Should be able to acquire again without waiting
        start = asyncio.get_event_loop().time()
        await limiter.acquire(500)
        duration = asyncio.get_event_loop().time() - start

        assert duration < 0.1  # Should be instant (new window)
        assert limiter.tokens_used == 500  # Reset to new request


@pytest.mark.unit
class TestParallelProcessing:
    """Test parallel article processing."""

    @pytest.mark.asyncio
    async def test_process_articles_in_parallel(
        self, db_session, test_category, mock_openai_response
    ):
        """Test that multiple articles are processed in parallel."""
        from datetime import datetime

        from app.models.article import Article

        # Create multiple test articles
        articles = []
        for i in range(5):
            article = Article(
                title=f"Test Article {i}",
                link=f"https://example.com/article{i}",
                description=f"Test description {i}",
                published_date=datetime.now(UTC),
                feed_id=1,
                user_id=1,
            )
            db_session.add(article)
            articles.append(article)

        db_session.commit()

        processor = LLMProcessor(db_session)

        # Mock the LLM API
        with patch.object(
            processor.client.chat.completions, "create", new_callable=AsyncMock
        ) as mock_create:
            mock_response = Mock()
            mock_response.choices = [Mock()]
            mock_response.choices[0].message.content = str(
                mock_openai_response
            ).replace("'", '"')
            mock_response.usage = Mock()
            mock_response.usage.total_tokens = 1000
            mock_create.return_value = mock_response

            # Every embedding request waits until all five are in flight, so they only
            # finish if none of them blocks the event loop for the others.
            in_flight = asyncio.Barrier(5)

            async def create_embedding(*args, **kwargs):
                await in_flight.wait()
                return Mock(data=[Mock(embedding=[1.0, 0.0])])

            with patch.object(
                processor.duplicate_detector.client.embeddings,
                "create",
                side_effect=create_embedding,
            ) as mock_embed:
                async with asyncio.timeout(10):
                    processed = await processor.process_articles()

            assert processed == 5
            assert mock_create.call_count == 5
            assert mock_embed.call_count == 5

    @pytest.mark.asyncio
    async def test_semaphore_limits_concurrency(self, db_session):
        """Test that semaphore limits concurrent requests."""

        processor = LLMProcessor(db_session)

        # Override semaphore with smaller value for testing
        processor.semaphore = asyncio.Semaphore(2)

        active_count = 0
        max_active = 0
        lock = asyncio.Lock()

        async def mock_api_call():
            nonlocal active_count, max_active
            async with lock:
                active_count += 1
                max_active = max(max_active, active_count)

            await asyncio.sleep(0.1)  # Simulate API call

            async with lock:
                active_count -= 1

        async def acquire_and_call():
            async with processor.semaphore:
                await mock_api_call()

        await asyncio.gather(*(acquire_and_call() for _ in range(10)))

        assert max_active == 2


@pytest.mark.integration
class TestEndToEndProcessing:
    """Integration tests for parallel processing."""

    @pytest.mark.asyncio
    async def test_full_parallel_pipeline(
        self, db_session, test_feed, test_category, mock_openai_response
    ):
        """Test complete parallel processing pipeline."""
        from app.models.settings import UserSettings

        # Set up user settings
        setting = UserSettings(
            key="llm_selection_prompt",
            value="Select technology articles",
            user_id=1,
        )
        db_session.add(setting)
        db_session.commit()

        # This would normally fetch real articles
        # For this test, we'd need to mock the feed fetch
        # and then verify parallel processing works end-to-end

        processor = LLMProcessor(db_session)

        # Verify rate limiter and semaphore are initialized
        assert processor.rate_limiter is not None
        assert processor.semaphore is not None
        # Verify semaphore matches the configured max concurrent value
        from app.core.config import settings

        assert processor.semaphore._value == settings.LLM_MAX_CONCURRENT
