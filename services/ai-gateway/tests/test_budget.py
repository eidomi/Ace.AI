"""Tests for token budget tracker."""

import pytest
import redis.asyncio as aioredis
from unittest.mock import AsyncMock, MagicMock, patch

from ai_gateway.budget import TokenBudgetTracker, UserTier, _TIER_LIMITS


class TestUserTier:
    def test_tier_limits(self):
        assert _TIER_LIMITS[UserTier.FREE] == 50
        assert _TIER_LIMITS[UserTier.PRO] == 500
        assert _TIER_LIMITS[UserTier.ENTERPRISE] == -1

    def test_tier_from_string(self):
        assert UserTier("free") == UserTier.FREE
        assert UserTier("pro") == UserTier.PRO
        assert UserTier("enterprise") == UserTier.ENTERPRISE


class TestTokenBudgetTracker:
    @pytest.fixture
    def mock_redis(self):
        mock = AsyncMock(spec=aioredis.Redis)
        mock.register_script = MagicMock(return_value=AsyncMock())
        mock.hget = AsyncMock(return_value=None)
        mock.hset = AsyncMock()
        mock.expire = AsyncMock()
        mock.hgetall = AsyncMock(return_value={})
        return mock

    @pytest.fixture
    def tracker(self, mock_redis):
        return TokenBudgetTracker(mock_redis)

    @pytest.mark.asyncio
    async def test_check_and_consume_allowed(self, tracker, mock_redis):
        # Lua script returns 1 = allowed
        tracker._check_script = AsyncMock(return_value=1)
        result = await tracker.check_and_consume("user-1", UserTier.FREE)
        assert result is True

    @pytest.mark.asyncio
    async def test_check_and_consume_exceeded(self, tracker, mock_redis):
        # Lua script returns 0 = exceeded
        tracker._check_script = AsyncMock(return_value=0)
        result = await tracker.check_and_consume("user-1", UserTier.FREE)
        assert result is False

    @pytest.mark.asyncio
    async def test_check_and_consume_unlimited(self, tracker, mock_redis):
        # Lua script returns 2 = unlimited
        tracker._check_script = AsyncMock(return_value=2)
        result = await tracker.check_and_consume("user-1", UserTier.ENTERPRISE)
        assert result is True

    @pytest.mark.asyncio
    async def test_string_tier_normalized(self, tracker, mock_redis):
        tracker._check_script = AsyncMock(return_value=1)
        result = await tracker.check_and_consume("user-1", "pro")
        assert result is True

    @pytest.mark.asyncio
    async def test_invalid_tier_defaults_to_free(self, tracker, mock_redis):
        tracker._check_script = AsyncMock(return_value=1)
        result = await tracker.check_and_consume("user-1", "unknown_tier")
        assert result is True
        # Verify budget was initialized with FREE limit
        mock_redis.hset.assert_called()

    @pytest.mark.asyncio
    async def test_get_usage_summary_empty(self, tracker, mock_redis):
        mock_redis.hgetall = AsyncMock(return_value={})
        summary = await tracker.get_usage_summary("user-1")
        assert summary["used"] == 0
        assert summary["limit"] == 50
        assert summary["remaining"] == 50

    @pytest.mark.asyncio
    async def test_record_token_usage(self, tracker, mock_redis):
        pipe = AsyncMock()
        pipe.__aenter__ = AsyncMock(return_value=pipe)
        pipe.__aexit__ = AsyncMock(return_value=False)
        mock_redis.pipeline = MagicMock(return_value=pipe)

        await tracker.record_token_usage("user-1", input_tokens=100, output_tokens=50)
        assert pipe.hincrby.call_count == 2

    def test_key_format(self, tracker):
        assert tracker._key("user-123") == "budget:user-123"
