"""Circuit breaker pattern for LLM provider resilience.

State machine:
  CLOSED -> OPEN:      5 failures within 60s window
  OPEN -> HALF_OPEN:   after 30s cooldown
  HALF_OPEN -> CLOSED: probe succeeds
  HALF_OPEN -> OPEN:   probe fails

Async lock prevents concurrent state transitions.
ProviderCaller wraps streaming calls with fallback chains.
"""

from __future__ import annotations

import asyncio
import time
from collections import deque
from collections.abc import AsyncGenerator
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

import structlog

from ai_gateway.models.router import ModelConfig, ModelRouter, Provider

logger = structlog.get_logger(__name__)


class BreakerState(StrEnum):
    CLOSED = "closed"  # Normal operation -- all requests pass through
    OPEN = "open"  # Failing -- all requests rejected immediately
    HALF_OPEN = "half_open"  # Probing -- allow one request to test recovery


@dataclass
class StreamChunk:
    """A chunk from a streaming LLM response."""

    type: str  # "content_delta" | "usage"
    text: str = ""
    input_tokens: int = 0
    output_tokens: int = 0


class CircuitBreaker:
    """Per-provider circuit breaker with automatic fallback.

    State transitions:
      CLOSED -> OPEN:       When failure_count >= threshold within window
      OPEN -> HALF_OPEN:    After cooldown_seconds have elapsed
      HALF_OPEN -> CLOSED:  When a probe request succeeds
      HALF_OPEN -> OPEN:    When a probe request fails (reset cooldown)
    """

    def __init__(
        self,
        provider: Provider,
        *,
        failure_threshold: int = 5,
        window_seconds: float = 60.0,
        cooldown_seconds: float = 30.0,
    ) -> None:
        self.provider = provider
        self._failure_threshold = failure_threshold
        self._window_seconds = window_seconds
        self._cooldown_seconds = cooldown_seconds

        self._state = BreakerState.CLOSED
        self._failures: deque[float] = deque()  # timestamps of recent failures
        self._opened_at: float = 0.0
        self._lock = asyncio.Lock()

        # Metrics (exposed via /metrics endpoint for Prometheus scraping)
        self.total_requests: int = 0
        self.total_failures: int = 0
        self.total_short_circuits: int = 0

    @property
    def state(self) -> BreakerState:
        """Current state (non-locking read for metrics)."""
        return self._state

    async def get_state(self) -> BreakerState:
        """Check current breaker state, transitioning OPEN -> HALF_OPEN if cooldown elapsed.

        Must be async to acquire the lock -- prevents concurrent requests from
        both seeing HALF_OPEN and sending duplicate probes.
        """
        async with self._lock:
            if self._state == BreakerState.OPEN:
                if time.monotonic() - self._opened_at >= self._cooldown_seconds:
                    self._state = BreakerState.HALF_OPEN
                    logger.info(
                        "circuit_breaker_half_open",
                        provider=self.provider,
                    )
            return self._state

    async def record_success(self) -> None:
        async with self._lock:
            if self._state == BreakerState.HALF_OPEN:
                self._state = BreakerState.CLOSED
                self._failures.clear()
                logger.info("circuit_breaker_closed", provider=self.provider)

    async def record_failure(self) -> None:
        async with self._lock:
            now = time.monotonic()
            self._failures.append(now)
            self.total_failures += 1

            # Evict failures outside the window
            cutoff = now - self._window_seconds
            while self._failures and self._failures[0] < cutoff:
                self._failures.popleft()

            if len(self._failures) >= self._failure_threshold:
                self._state = BreakerState.OPEN
                self._opened_at = now
                logger.warning(
                    "circuit_breaker_opened",
                    provider=self.provider,
                    failures=len(self._failures),
                )

            elif self._state == BreakerState.HALF_OPEN:
                # Probe failed -- back to OPEN with fresh cooldown
                self._state = BreakerState.OPEN
                self._opened_at = now
                logger.warning(
                    "circuit_breaker_probe_failed",
                    provider=self.provider,
                )

    async def is_request_allowed(self) -> bool:
        """Check if a request should be attempted."""
        current = await self.get_state()
        if current == BreakerState.CLOSED:
            return True
        if current == BreakerState.HALF_OPEN:
            return True  # Allow one probe
        # OPEN -- reject immediately
        self.total_short_circuits += 1
        return False


class CircuitBreakerRegistry:
    """Manages per-provider circuit breakers and orchestrates fallback chains."""

    def __init__(self, model_router: ModelRouter) -> None:
        self._breakers: dict[Provider, CircuitBreaker] = {
            provider: CircuitBreaker(provider) for provider in Provider
        }
        self._model_router = model_router
        self._provider_clients: dict[Provider, Any] = {}

    def get(self, provider: Provider | str) -> ProviderCaller:
        if isinstance(provider, str):
            provider = Provider(provider)
        return ProviderCaller(
            primary_breaker=self._breakers[provider],
            registry=self,
            model_router=self._model_router,
        )

    def register_client(self, provider: Provider, client: Any) -> None:
        self._provider_clients[provider] = client

    def get_client(self, provider: Provider) -> Any:
        return self._provider_clients.get(provider)

    def get_breaker(self, provider: Provider) -> CircuitBreaker:
        return self._breakers[provider]


class ProviderCaller:
    """Wraps LLM calls with circuit breaker protection and automatic fallback."""

    def __init__(
        self,
        primary_breaker: CircuitBreaker,
        registry: CircuitBreakerRegistry,
        model_router: ModelRouter,
    ) -> None:
        self._primary = primary_breaker
        self._registry = registry
        self._router = model_router

    async def call_streaming(
        self,
        provider: Provider | str,
        model: str,
        system: str,
        messages: list[dict],
    ) -> AsyncGenerator[StreamChunk, None]:
        """Stream LLM response with circuit breaker and fallback chain.

        Fallback order: Primary provider -> Other providers (same tier) -> Lower tier -> Error
        """
        if isinstance(provider, str):
            provider = Provider(provider)

        # Build the complete attempt chain: primary + fallbacks
        attempts: list[tuple[Provider, str]] = [(provider, model)]

        if not await self._primary.is_request_allowed():
            # Primary is OPEN -- skip directly to fallbacks
            attempts = []

        fallbacks = self._router.get_fallback_chain(
            failed_provider=provider,
            tier=self._router.classify("chat", messages).tier,
        )
        for fb_model in fallbacks:
            fb_breaker = self._registry._breakers[fb_model.provider]
            if await fb_breaker.is_request_allowed():
                attempts.append((fb_model.provider, fb_model.model_id))

        last_error: Exception | None = None

        for attempt_provider, attempt_model in attempts:
            breaker = self._registry._breakers[attempt_provider]
            breaker.total_requests += 1

            try:
                client = self._registry.get_client(attempt_provider)
                if client is None:
                    raise RuntimeError(
                        f"No client registered for provider: {attempt_provider}"
                    )

                async for chunk in client.stream(
                    model=attempt_model,
                    system=system,
                    messages=messages,
                ):
                    yield chunk

                # If we get here, the stream completed successfully
                await breaker.record_success()
                return

            except Exception as exc:
                last_error = exc
                await breaker.record_failure()
                logger.warning(
                    "provider_call_failed",
                    provider=attempt_provider,
                    model=attempt_model,
                    error=str(exc),
                )
                continue  # Try next provider in chain

        # All providers failed
        if last_error is not None:
            raise last_error
        raise RuntimeError("All LLM providers are currently unavailable")


__all__ = [
    "BreakerState",
    "CircuitBreaker",
    "CircuitBreakerRegistry",
    "ProviderCaller",
    "StreamChunk",
]
