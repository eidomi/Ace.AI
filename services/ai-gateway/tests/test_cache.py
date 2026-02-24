"""Tests for L1 exact-match cache."""

import json
import time
from unittest.mock import AsyncMock, MagicMock

import pytest
import redis.asyncio as aioredis

from ai_gateway.cache import CacheChain, CachedResponse


class TestCacheChain:
    @pytest.fixture
    def mock_redis(self):
        return AsyncMock(spec=aioredis.Redis)

    @pytest.fixture
    def cache(self, mock_redis):
        return CacheChain(mock_redis, l1_ttl=3600)

    def test_build_key_deterministic(self, cache):
        messages = [{"role": "user", "content": "hello"}]
        key1 = cache.build_key("model-a", messages)
        key2 = cache.build_key("model-a", messages)
        assert key1 == key2
        assert key1.startswith("cache:chat:")

    def test_build_key_different_for_different_models(self, cache):
        messages = [{"role": "user", "content": "hello"}]
        key1 = cache.build_key("model-a", messages)
        key2 = cache.build_key("model-b", messages)
        assert key1 != key2

    def test_build_key_different_for_different_messages(self, cache):
        key1 = cache.build_key("model-a", [{"role": "user", "content": "hello"}])
        key2 = cache.build_key("model-a", [{"role": "user", "content": "goodbye"}])
        assert key1 != key2

    @pytest.mark.asyncio
    async def test_lookup_miss(self, cache, mock_redis):
        mock_redis.get = AsyncMock(return_value=None)
        result = await cache.lookup("cache:chat:abc", [])
        assert result is None

    @pytest.mark.asyncio
    async def test_lookup_hit(self, cache, mock_redis):
        cached_data = json.dumps({
            "content": "Hello there",
            "model": "claude-sonnet",
            "created_at": time.time(),
        })
        mock_redis.get = AsyncMock(return_value=cached_data)
        result = await cache.lookup("cache:chat:abc", [])
        assert result is not None
        assert result.content == "Hello there"
        assert result.model == "claude-sonnet"
        assert result.cache_tier == "L1_exact"

    @pytest.mark.asyncio
    async def test_store_uses_setex(self, cache, mock_redis):
        mock_redis.setex = AsyncMock()
        await cache.store(
            "cache:chat:abc",
            "claude-sonnet",
            [{"role": "user", "content": "test"}],
            "response text",
        )
        mock_redis.setex.assert_called_once()
        args = mock_redis.setex.call_args
        assert args[0][0] == "cache:chat:abc"
        assert args[0][1] == 3600  # TTL

    @pytest.mark.asyncio
    async def test_lookup_error_returns_none(self, cache, mock_redis):
        mock_redis.get = AsyncMock(side_effect=Exception("Redis down"))
        result = await cache.lookup("cache:chat:abc", [])
        assert result is None  # Best-effort, no crash

    @pytest.mark.asyncio
    async def test_store_error_does_not_raise(self, cache, mock_redis):
        mock_redis.setex = AsyncMock(side_effect=Exception("Redis down"))
        # Should not raise
        await cache.store("key", "model", [], "content")
