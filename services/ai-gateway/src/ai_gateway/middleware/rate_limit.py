"""Sliding window rate limiter using Redis ZSET.

Each request is stored as a member with score = timestamp.
To check the limit, we count members within the sliding window.
Atomic via MULTI/EXEC pipeline.

Returns 429 with Retry-After header when limit is exceeded.
Adds X-RateLimit-Limit, X-RateLimit-Remaining, X-RateLimit-Reset headers.
"""

from __future__ import annotations

import time
import uuid

import redis.asyncio as redis
import structlog
from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import JSONResponse

from ai_gateway.response import error_response

logger = structlog.get_logger(__name__)


class SlidingWindowRateLimiter:
    """Sliding window rate limiter backed by Redis sorted sets.

    Each request is stored as a member with score = timestamp.
    To check the limit, we count members within the sliding window.
    Atomic via MULTI/EXEC pipeline.
    """

    def __init__(
        self,
        redis_client: redis.Redis,
        window_seconds: int = 60,
        max_requests: int = 20,
    ) -> None:
        self._redis = redis_client
        self.window_seconds = window_seconds
        self.max_requests = max_requests

    async def check(
        self, identifier: str, endpoint: str
    ) -> tuple[bool, int, int]:
        """Check if request is allowed.

        Args:
            identifier: User ID or IP address for rate limiting.
            endpoint: Endpoint path for per-endpoint limits.

        Returns:
            (allowed, remaining, reset_at_unix)
        """
        key = f"rate:{identifier}:{endpoint}"
        now = time.time()
        window_start = now - self.window_seconds

        pipe = self._redis.pipeline(transaction=True)

        # Remove expired entries outside the sliding window
        pipe.zremrangebyscore(key, 0, window_start)

        # Count current entries in window
        pipe.zcard(key)

        # Add current request (score = timestamp, member = unique)
        member = f"{now}:{uuid.uuid4().hex[:8]}"
        pipe.zadd(key, {member: now})

        # Set TTL so key auto-expires if user goes idle
        pipe.expire(key, self.window_seconds + 1)

        results = await pipe.execute()
        current_count = results[1]  # zcard result (before adding this request)

        allowed = current_count < self.max_requests
        remaining = max(0, self.max_requests - current_count - 1)
        reset_at = int(now + self.window_seconds)

        if not allowed:
            # Remove the request we just added -- it was not allowed
            await self._redis.zrem(key, member)
            remaining = 0

        return allowed, remaining, reset_at


# Path prefix -> (max_requests, window_seconds)
_RATE_LIMIT_TIERS: dict[str, tuple[int, int]] = {
    "/v1/ai/chat": (20, 60),  # Tier 2: AI Write
    "/v1/ai/summarize": (20, 60),
    "/v1/ai/translate": (20, 60),
    "/v1/ai/conversations": (100, 60),  # Tier 3: AI Read
    "/v1/ai/autocomplete": (100, 60),
}

# Paths exempt from rate limiting
_EXEMPT_PATHS = frozenset({"/internal/health", "/internal/metrics"})


class RateLimitMiddleware(BaseHTTPMiddleware):
    """FastAPI middleware that enforces sliding window rate limits.

    Adds rate limit headers to all responses and returns 429
    with Retry-After when the limit is exceeded.
    """

    def __init__(
        self,
        app,
        redis_client: redis.Redis,
        default_max_requests: int = 20,
        default_window_seconds: int = 60,
    ) -> None:
        super().__init__(app)
        self._redis = redis_client
        self._default_max = default_max_requests
        self._default_window = default_window_seconds
        self._limiters: dict[str, SlidingWindowRateLimiter] = {}

    def _get_limiter(self, path: str) -> SlidingWindowRateLimiter:
        """Get or create a rate limiter for the given path."""
        # Match against tier prefixes
        for prefix, (max_req, window) in _RATE_LIMIT_TIERS.items():
            if path.startswith(prefix):
                cache_key = prefix
                if cache_key not in self._limiters:
                    self._limiters[cache_key] = SlidingWindowRateLimiter(
                        self._redis,
                        window_seconds=window,
                        max_requests=max_req,
                    )
                return self._limiters[cache_key]

        # Default limiter
        if "__default__" not in self._limiters:
            self._limiters["__default__"] = SlidingWindowRateLimiter(
                self._redis,
                window_seconds=self._default_window,
                max_requests=self._default_max,
            )
        return self._limiters["__default__"]

    async def dispatch(
        self, request: Request, call_next: RequestResponseEndpoint
    ) -> Response:
        path = request.url.path

        # Skip rate limiting for health/metrics endpoints
        if path in _EXEMPT_PATHS:
            return await call_next(request)

        # Use user_id if available (set by auth), fallback to client IP
        identifier = getattr(request.state, "user_id", None)
        if identifier is None:
            identifier = request.client.host if request.client else "unknown"

        limiter = self._get_limiter(path)

        try:
            allowed, remaining, reset_at = await limiter.check(identifier, path)
        except Exception:
            # Rate limiting is best-effort -- don't fail the request
            logger.warning("rate_limit_check_failed", exc_info=True)
            return await call_next(request)

        if not allowed:
            retry_after = max(1, reset_at - int(time.time()))
            return JSONResponse(
                status_code=429,
                content=error_response(
                    code="rate_limit_exceeded",
                    message="Too many requests. Please try again later.",
                    status_code=429,
                    details={"retry_after": retry_after},
                ),
                headers={
                    "Retry-After": str(retry_after),
                    "X-RateLimit-Limit": str(limiter.max_requests),
                    "X-RateLimit-Remaining": "0",
                    "X-RateLimit-Reset": str(reset_at),
                },
            )

        response = await call_next(request)

        # Add rate limit headers to successful responses
        response.headers["X-RateLimit-Limit"] = str(limiter.max_requests)
        response.headers["X-RateLimit-Remaining"] = str(remaining)
        response.headers["X-RateLimit-Reset"] = str(reset_at)

        return response


__all__ = ["RateLimitMiddleware", "SlidingWindowRateLimiter"]
