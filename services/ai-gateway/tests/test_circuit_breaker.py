"""Tests for circuit breaker state machine."""

import asyncio
import time
from unittest.mock import patch

import pytest
from ai_gateway.circuit_breaker import BreakerState, CircuitBreaker
from ai_gateway.models.router import Provider


@pytest.fixture
def breaker():
    return CircuitBreaker(
        Provider.ANTHROPIC,
        failure_threshold=3,
        window_seconds=10.0,
        cooldown_seconds=2.0,
    )


class TestCircuitBreaker:
    @pytest.mark.asyncio
    async def test_starts_closed(self, breaker):
        assert breaker.state == BreakerState.CLOSED
        assert await breaker.is_request_allowed()

    @pytest.mark.asyncio
    async def test_stays_closed_below_threshold(self, breaker):
        await breaker.record_failure()
        await breaker.record_failure()
        assert breaker.state == BreakerState.CLOSED
        assert await breaker.is_request_allowed()

    @pytest.mark.asyncio
    async def test_opens_after_threshold_failures(self, breaker):
        for _ in range(3):
            await breaker.record_failure()
        assert breaker.state == BreakerState.OPEN
        assert not await breaker.is_request_allowed()

    @pytest.mark.asyncio
    async def test_transitions_to_half_open_after_cooldown(self, breaker):
        for _ in range(3):
            await breaker.record_failure()
        assert breaker.state == BreakerState.OPEN

        # Simulate cooldown elapsed
        breaker._opened_at = time.monotonic() - 3.0  # past 2s cooldown
        state = await breaker.get_state()
        assert state == BreakerState.HALF_OPEN

    @pytest.mark.asyncio
    async def test_half_open_allows_probe(self, breaker):
        for _ in range(3):
            await breaker.record_failure()
        breaker._opened_at = time.monotonic() - 3.0
        assert await breaker.is_request_allowed()  # transitions to HALF_OPEN

    @pytest.mark.asyncio
    async def test_half_open_closes_on_success(self, breaker):
        for _ in range(3):
            await breaker.record_failure()
        breaker._opened_at = time.monotonic() - 3.0
        await breaker.get_state()  # HALF_OPEN
        await breaker.record_success()
        assert breaker.state == BreakerState.CLOSED

    @pytest.mark.asyncio
    async def test_half_open_reopens_on_failure(self, breaker):
        for _ in range(3):
            await breaker.record_failure()
        breaker._opened_at = time.monotonic() - 3.0
        await breaker.get_state()  # HALF_OPEN
        await breaker.record_failure()
        assert breaker.state == BreakerState.OPEN

    @pytest.mark.asyncio
    async def test_failures_outside_window_are_evicted(self, breaker):
        # Record 2 failures, then wait past the window, then add 1 more
        await breaker.record_failure()
        await breaker.record_failure()
        # Manually age the failures
        now = time.monotonic()
        breaker._failures.clear()
        breaker._failures.append(now - 15.0)  # outside 10s window
        breaker._failures.append(now - 15.0)

        await breaker.record_failure()
        # Only 1 failure within window, should still be CLOSED
        assert breaker.state == BreakerState.CLOSED

    @pytest.mark.asyncio
    async def test_metrics_tracked(self, breaker):
        breaker.total_requests += 1
        await breaker.record_failure()
        assert breaker.total_failures == 1

        # Open the breaker
        await breaker.record_failure()
        await breaker.record_failure()
        assert breaker.state == BreakerState.OPEN

        # Short circuit
        assert not await breaker.is_request_allowed()
        assert breaker.total_short_circuits == 1
