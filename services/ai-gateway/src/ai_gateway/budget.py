"""Token budget enforcement with atomic Lua script.

Uses Redis HASH per user: budget:{user_id} -> {used, limit, reset_at}
Lua script performs atomic check-and-increment to prevent TOCTOU races.

Tiers: free=50/day, pro=500/day, enterprise=unlimited (-1).
Reset at midnight UTC.
"""

from __future__ import annotations

import time
from enum import StrEnum

import redis.asyncio as redis
import structlog

logger = structlog.get_logger(__name__)


class UserTier(StrEnum):
    FREE = "free"
    PRO = "pro"
    ENTERPRISE = "enterprise"


# Daily request limits per tier
_TIER_LIMITS: dict[UserTier, int] = {
    UserTier.FREE: 50,
    UserTier.PRO: 500,
    UserTier.ENTERPRISE: -1,  # -1 = unlimited
}

_SECONDS_IN_DAY = 86400


class TokenBudgetTracker:
    """Redis-backed daily request budget enforcement.

    Uses Redis HASH per user:
      budget:{user_id} -> {used: int, limit: int, reset_at: float}

    The check-and-increment is performed atomically via a Lua script
    to prevent TOCTOU races under concurrent requests from the same user.
    """

    # Lua script: atomic check-and-increment.
    # Returns 1 if allowed (and increments), 0 if budget exceeded, 2 if unlimited.
    _CHECK_AND_INCREMENT_LUA = """
    local key = KEYS[1]
    local limit = tonumber(redis.call('HGET', key, 'limit') or '0')
    if limit == -1 then
        return 2
    end
    local used = tonumber(redis.call('HGET', key, 'used') or '0')
    if used >= limit then
        return 0
    end
    redis.call('HINCRBY', key, 'used', 1)
    return 1
    """

    def __init__(self, redis_client: redis.Redis) -> None:
        self._redis = redis_client
        self._check_script = self._redis.register_script(
            self._CHECK_AND_INCREMENT_LUA
        )

    def _key(self, user_id: str) -> str:
        return f"budget:{user_id}"

    async def _ensure_budget_exists(self, user_id: str, tier: UserTier) -> None:
        """Initialize or reset budget if expired."""
        key = self._key(user_id)
        reset_at = await self._redis.hget(key, "reset_at")

        now = time.time()
        if reset_at is None or float(reset_at) <= now:
            # Calculate next midnight UTC
            next_reset = now - (now % _SECONDS_IN_DAY) + _SECONDS_IN_DAY
            limit = _TIER_LIMITS[tier]

            await self._redis.hset(
                key,
                mapping={
                    "used": 0,
                    "limit": limit,
                    "reset_at": next_reset,
                },
            )
            # TTL slightly beyond reset to auto-cleanup stale keys
            await self._redis.expire(key, _SECONDS_IN_DAY + 3600)

    async def check_and_consume(
        self, user_id: str, tier: str | UserTier = UserTier.FREE
    ) -> bool:
        """Atomically check budget and consume one request unit.

        Returns True if the request was allowed (and the counter was
        incremented), False if the budget is exhausted.
        """
        # Normalize tier string to UserTier enum
        if isinstance(tier, str):
            try:
                tier = UserTier(tier)
            except ValueError:
                tier = UserTier.FREE

        await self._ensure_budget_exists(user_id, tier)
        result = await self._check_script(keys=[self._key(user_id)])
        return result != 0  # 1 = allowed, 2 = unlimited, 0 = exceeded

    async def record_token_usage(
        self,
        user_id: str,
        input_tokens: int = 0,
        output_tokens: int = 0,
    ) -> None:
        """Record token counts for analytics (best-effort, post-stream).

        Request counting is handled atomically by check_and_consume().
        This method only tracks token totals for billing dashboards.
        """
        key = self._key(user_id)
        try:
            async with self._redis.pipeline(transaction=False) as pipe:
                pipe.hincrby(key, "total_input_tokens", input_tokens)
                pipe.hincrby(key, "total_output_tokens", output_tokens)
                await pipe.execute()
        except Exception:
            logger.warning(
                "failed_to_record_token_usage",
                user_id=user_id,
                exc_info=True,
            )

    async def get_reset_time(self, user_id: str) -> float:
        """Return epoch timestamp when budget resets."""
        raw = await self._redis.hget(self._key(user_id), "reset_at")
        if raw is None:
            now = time.time()
            return now - (now % _SECONDS_IN_DAY) + _SECONDS_IN_DAY
        return float(raw)

    async def get_usage_summary(self, user_id: str) -> dict:
        """Return current usage for display in Nova UI."""
        key = self._key(user_id)
        values = await self._redis.hgetall(key)
        if not values:
            return {"used": 0, "limit": 50, "remaining": 50}

        used = int(values.get(b"used", 0))
        limit = int(values.get(b"limit", 50))
        return {
            "used": used,
            "limit": "unlimited" if limit == -1 else limit,
            "remaining": "unlimited" if limit == -1 else max(0, limit - used),
            "reset_at": float(values.get(b"reset_at", 0)),
            "total_input_tokens": int(values.get(b"total_input_tokens", 0)),
            "total_output_tokens": int(values.get(b"total_output_tokens", 0)),
        }


__all__ = ["TokenBudgetTracker", "UserTier"]
