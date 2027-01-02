"""Token-based rate limiter for LLM API calls."""

import asyncio
import logging
import time

logger = logging.getLogger(__name__)

# Rough length of a token in characters; lower than the usual ~4 for English
# so that other scripts are not under-estimated.
CHARS_PER_TOKEN = 3


class TokenBucketRateLimiter:
    """
    Token bucket rate limiter for managing TPM (tokens per minute) limits.

    Tracks token usage over a sliding window and ensures we stay within
    the configured TPM limit.
    """

    def __init__(self, tpm_limit: int):
        """
        Initialize rate limiter.

        Args:
            tpm_limit: Tokens per minute limit
        """
        self.tpm_limit = tpm_limit
        self.tokens_used = 0
        self.window_start = time.time()
        self.lock = asyncio.Lock()

    async def acquire(self, estimated_tokens: int) -> None:
        """
        Wait until we can proceed with a request that uses estimated_tokens.

        This implements a sliding window approach:
        - If we're in a new minute window, reset the counter
        - If we would exceed the limit, wait until the next window
        - Track the tokens we're about to use

        Args:
            estimated_tokens: Estimated tokens for the request
        """
        async with self.lock:
            current_time = time.time()
            elapsed = current_time - self.window_start

            # If more than 60 seconds elapsed, start a new window
            if elapsed >= 60:
                self.tokens_used = 0
                self.window_start = current_time
                elapsed = 0

            # If adding this request would exceed limit, wait
            if self.tokens_used + estimated_tokens > self.tpm_limit:
                sleep_time = 60 - elapsed
                logger.info(
                    f"Rate limit: {self.tokens_used}/{self.tpm_limit} tokens used. "
                    f"Waiting {sleep_time:.1f}s for new window..."
                )
                await asyncio.sleep(sleep_time)

                # Reset for new window
                self.tokens_used = 0
                self.window_start = time.time()

            # Reserve tokens for this request
            self.tokens_used += estimated_tokens
            logger.debug(
                f"Rate limiter: reserved {estimated_tokens} tokens. "
                f"Total: {self.tokens_used}/{self.tpm_limit}"
            )

    def report_actual_usage(self, actual_tokens: int, estimated_tokens: int) -> None:
        """
        Update token count with actual usage.

        This adjusts our tracking based on the actual tokens used vs estimated.

        Args:
            actual_tokens: Actual tokens used from API response
            estimated_tokens: Our estimated tokens
        """
        difference = actual_tokens - estimated_tokens
        self.tokens_used += difference

        if abs(difference) > 100:
            logger.debug(
                f"Token estimation off by {difference}. "
                f"Estimated: {estimated_tokens}, Actual: {actual_tokens}"
            )


def estimate_tokens(text: str, model: str = "gpt-4") -> int:
    """
    Estimate the number of tokens in a text string.

    Counts characters and rounds up. It needs no vocabulary file (and so no
    download), works for any provider's model, and is a little generous so the
    limiter does not under-reserve. The provider's reported usage corrects it
    afterwards.

    Args:
        text: The text to count tokens for
        model: The model name (unused; kept for callers)

    Returns:
        Estimated token count (at least 1 for a non-empty text)
    """
    return -(-len(text) // CHARS_PER_TOKEN)


def estimate_request_tokens(
    system_prompt: str,
    user_prompt: str,
    model: str = "gpt-4",
    response_buffer: int = 500,
) -> int:
    """
    Estimate total tokens for a chat completion request.

    Includes system prompt, user prompt, and estimated response tokens.

    Args:
        system_prompt: The system prompt
        user_prompt: The user prompt
        model: The model name
        response_buffer: Estimated tokens for the response (conservative estimate)

    Returns:
        Total estimated tokens (input + output)
    """
    input_tokens = estimate_tokens(system_prompt, model) + estimate_tokens(
        user_prompt, model
    )
    # Add overhead for message structure (~4 tokens per message)
    overhead = 8
    total = input_tokens + overhead + response_buffer

    return total
