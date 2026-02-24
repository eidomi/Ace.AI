"""LLM provider implementations for streaming chat completions.

BaseProvider defines the protocol. AnthropicProvider implements real
streaming via httpx. MockProvider is used when ANTHROPIC_API_KEY is not set.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncGenerator
from typing import Any, Protocol, runtime_checkable

import httpx
import structlog

from ai_gateway.circuit_breaker import StreamChunk
from ai_gateway.config import settings

logger = structlog.get_logger(__name__)


@runtime_checkable
class BaseProvider(Protocol):
    """Protocol defining the LLM provider interface."""

    async def stream(
        self,
        model: str,
        system: str,
        messages: list[dict[str, Any]],
        *,
        max_tokens: int = 4096,
    ) -> AsyncGenerator[StreamChunk, None]:
        """Stream a chat completion response.

        Yields StreamChunk objects with type="content_delta" for text tokens
        and type="usage" for token counts at stream end.
        """
        ...  # pragma: no cover


class AnthropicProvider:
    """Anthropic Messages API streaming provider via httpx.

    Uses the Anthropic REST API directly (not the SDK) for fine-grained
    control over streaming, timeouts, and error handling.
    """

    def __init__(
        self,
        api_key: str,
        base_url: str = "https://api.anthropic.com",
        timeout: float = 120.0,
    ) -> None:
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self._client = httpx.AsyncClient(
            base_url=self._base_url,
            timeout=httpx.Timeout(timeout, connect=10.0),
            headers={
                "x-api-key": self._api_key,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            },
        )

    async def stream(
        self,
        model: str,
        system: str,
        messages: list[dict[str, Any]],
        *,
        max_tokens: int = 4096,
    ) -> AsyncGenerator[StreamChunk, None]:
        """Stream from Anthropic Messages API.

        Parses SSE events from the Anthropic streaming response and yields
        StreamChunk objects for content deltas and usage.
        """
        # Convert messages to Anthropic format
        anthropic_messages = []
        for msg in messages:
            anthropic_messages.append(
                {
                    "role": msg["role"],
                    "content": msg["content"],
                }
            )

        payload = {
            "model": model,
            "max_tokens": max_tokens,
            "system": system,
            "messages": anthropic_messages,
            "stream": True,
        }

        input_tokens = 0
        output_tokens = 0

        async with self._client.stream(
            "POST",
            "/v1/messages",
            json=payload,
        ) as response:
            if response.status_code != 200:
                body = await response.aread()
                raise httpx.HTTPStatusError(
                    f"Anthropic API error: {response.status_code}",
                    request=response.request,
                    response=response,
                )

            async for line in response.aiter_lines():
                if not line.startswith("data: "):
                    continue

                data_str = line[6:]  # Strip "data: " prefix
                if data_str.strip() == "[DONE]":
                    break

                try:
                    event = json.loads(data_str)
                except json.JSONDecodeError:
                    continue

                event_type = event.get("type", "")

                if event_type == "content_block_delta":
                    delta = event.get("delta", {})
                    if delta.get("type") == "text_delta":
                        yield StreamChunk(
                            type="content_delta",
                            text=delta.get("text", ""),
                        )

                elif event_type == "message_start":
                    usage = event.get("message", {}).get("usage", {})
                    input_tokens = usage.get("input_tokens", 0)

                elif event_type == "message_delta":
                    usage = event.get("usage", {})
                    output_tokens = usage.get("output_tokens", 0)

        # Emit final usage chunk
        yield StreamChunk(
            type="usage",
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )

    async def close(self) -> None:
        """Close the underlying httpx client."""
        await self._client.aclose()


class MockProvider:
    """Mock LLM provider for development and testing.

    Yields fake tokens to simulate streaming behavior without
    requiring an API key or network access.
    """

    def __init__(self, delay_per_token: float = 0.02) -> None:
        self._delay = delay_per_token

    async def stream(
        self,
        model: str,
        system: str,
        messages: list[dict[str, Any]],
        *,
        max_tokens: int = 4096,
    ) -> AsyncGenerator[StreamChunk, None]:
        """Simulate a streaming LLM response with fake tokens."""
        # Extract last user message for contextual mock response
        last_user_msg = ""
        for msg in reversed(messages):
            if msg["role"] == "user":
                last_user_msg = (
                    msg["content"]
                    if isinstance(msg["content"], str)
                    else str(msg["content"])
                )
                break

        mock_response = (
            f"This is a mock response from the {model} model. "
            f'You asked: "{last_user_msg[:100]}". '
            "In production, this would be a real LLM response with "
            "streaming tokens. The AI Gateway is working correctly -- "
            "set ANTHROPIC_API_KEY to enable real responses."
        )

        # Simulate token-by-token streaming
        words = mock_response.split(" ")
        for i, word in enumerate(words):
            token = word if i == 0 else " " + word
            yield StreamChunk(type="content_delta", text=token)
            await asyncio.sleep(self._delay)

        # Emit usage
        yield StreamChunk(
            type="usage",
            input_tokens=len(last_user_msg.split()),
            output_tokens=len(words),
        )

    async def close(self) -> None:
        """No-op for mock provider."""
        pass


def create_provider() -> BaseProvider:
    """Factory: create the appropriate provider based on configuration.

    Returns AnthropicProvider if ANTHROPIC_API_KEY is set,
    otherwise falls back to MockProvider for local development.
    """
    if settings.anthropic_api_key:
        logger.info(
            "using_anthropic_provider",
            base_url=settings.anthropic_base_url,
        )
        return AnthropicProvider(
            api_key=settings.anthropic_api_key,
            base_url=settings.anthropic_base_url,
        )

    logger.warning(
        "using_mock_provider",
        reason="ANTHROPIC_API_KEY not set",
    )
    return MockProvider()


__all__ = [
    "AnthropicProvider",
    "BaseProvider",
    "MockProvider",
    "StreamChunk",
    "create_provider",
]
