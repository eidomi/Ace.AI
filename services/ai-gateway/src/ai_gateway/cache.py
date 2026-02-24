"""L1 exact-match cache for LLM responses.

Uses Redis STRING with SHA256 key derived from model + messages.
POC implements L1 only; L2 semantic similarity is reserved for production.

Cache key: cache:chat:{sha256(model + messages)}
Cache value: JSON string with content, model, created_at
TTL: configurable (default 1 hour)
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass
from typing import Any

import redis.asyncio as redis
import structlog

logger = structlog.get_logger(__name__)


@dataclass
class CachedResponse:
    """A cached LLM response."""

    content: str
    model: str
    created_at: float
    cache_tier: str  # "L1_exact"


class CacheChain:
    """L1 exact-match cache for LLM responses.

    L1: SHA256(model + messages) -> Redis STRING -> response
    Hit rate: ~15-20% (identical questions are common: "what's the weather",
    "translate this page", etc.)
    """

    def __init__(
        self,
        redis_client: redis.Redis,
        *,
        l1_ttl: int = 3600,  # 1 hour
    ) -> None:
        self._redis = redis_client
        self._l1_ttl = l1_ttl

    def build_key(self, model: str, messages: list[dict[str, Any]]) -> str:
        """Deterministic cache key from model + message content."""
        canonical = json.dumps(
            {"model": model, "messages": messages},
            sort_keys=True,
            ensure_ascii=True,
        )
        return f"cache:chat:{hashlib.sha256(canonical.encode()).hexdigest()}"

    async def lookup(
        self,
        key: str,
        messages: list[dict[str, Any]],
    ) -> CachedResponse | None:
        """Check L1 exact match cache. Returns None on miss."""
        try:
            raw = await self._redis.get(key)
            if raw is not None:
                data = json.loads(raw)
                logger.debug("cache_hit", tier="L1_exact", key=key[:32])
                return CachedResponse(
                    content=data["content"],
                    model=data["model"],
                    created_at=data["created_at"],
                    cache_tier="L1_exact",
                )
        except Exception:
            # Cache is best-effort -- never fail the request
            logger.warning("cache_lookup_error", key=key[:32], exc_info=True)

        return None

    async def store(
        self,
        key: str,
        model: str,
        messages: list[dict[str, Any]],
        content: str,
    ) -> None:
        """Store response in L1 exact match cache."""
        try:
            now = time.time()
            payload = json.dumps(
                {
                    "content": content,
                    "model": model,
                    "created_at": now,
                }
            )
            await self._redis.setex(key, self._l1_ttl, payload)
            logger.debug("cache_store", tier="L1_exact", key=key[:32])
        except Exception:
            # Best-effort -- don't fail the request on cache write errors
            logger.warning("cache_store_error", key=key[:32], exc_info=True)


__all__ = ["CacheChain", "CachedResponse"]
