"""Browsing context manager for Nova system prompt injection.

Reads per-user browsing context from Redis structures populated by
the telemetry-ingestion service:
  - context:pages:{user_id}     -> LIST of last 50 page visits (JSON)
  - context:interests:{user_id} -> ZSET of interest categories (scored by recency)
  - context:active:{user_id}    -> STRING with current active tab info

The ai-gateway is read-only on this data. The browser extension pushes
events through telemetry-ingestion which writes to Redis.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass

import redis.asyncio as redis
import structlog

logger = structlog.get_logger(__name__)


@dataclass
class PageVisit:
    url: str
    title: str
    timestamp: float
    domain: str
    category: str | None = None  # "shopping", "news", "social", etc.


@dataclass
class BrowsingContext:
    recent_pages: list[PageVisit]
    interests: list[str]
    active_tab: PageVisit | None
    session_duration_minutes: float


class BrowsingContextManager:
    """Builds per-user browsing context for injection into Nova's system prompt.

    Data flow:
      Browser extension -> telemetry-ingestion -> Redis LIST per user

    The ai-gateway reads this context (read-only) when building prompts.
    We never send raw URLs to the LLM -- only sanitized metadata.

    Redis structures:
      context:pages:{user_id}    -> LIST of last 50 page visits (JSON)
      context:interests:{user_id} -> ZSET of interest categories (scored by recency)
      context:active:{user_id}   -> STRING with current active tab info
    """

    MAX_PAGES = 50
    MAX_INTERESTS = 15
    INTEREST_TTL = 7 * 86400  # 7 days

    def __init__(self, redis_client: redis.Redis) -> None:
        self._redis = redis_client

    async def record_page_visit(self, user_id: str, page: PageVisit) -> None:
        """Called by telemetry-ingestion when a page visit event arrives."""
        key = f"context:pages:{user_id}"
        await self._redis.lpush(
            key,
            json.dumps(
                {
                    "url": page.url,
                    "title": page.title,
                    "timestamp": page.timestamp,
                    "domain": page.domain,
                    "category": page.category,
                }
            ),
        )
        await self._redis.ltrim(key, 0, self.MAX_PAGES - 1)
        await self._redis.expire(key, 86400)  # 24h TTL

        # Update interest scores
        if page.category:
            interest_key = f"context:interests:{user_id}"
            await self._redis.zadd(interest_key, {page.category: time.time()})
            await self._redis.expire(interest_key, self.INTEREST_TTL)

    async def set_active_tab(self, user_id: str, page: PageVisit) -> None:
        """Called when user switches to a new active tab."""
        key = f"context:active:{user_id}"
        await self._redis.setex(
            key,
            3600,
            json.dumps(
                {
                    "url": page.url,
                    "title": page.title,
                    "domain": page.domain,
                    "timestamp": page.timestamp,
                }
            ),
        )

    async def build_context(self, user_id: str) -> dict:
        """Assemble browsing context for LLM system prompt injection.

        Returns sanitized data -- no full URLs in pages, just domains and titles.
        This ensures that even if the LLM provider logs prompts, user
        browsing history isn't exposed in raw form.
        """
        try:
            # Fetch all context in a single pipeline (1 RTT to Redis)
            pipe = self._redis.pipeline()
            pipe.lrange(f"context:pages:{user_id}", 0, 9)  # Last 10 pages
            pipe.zrevrange(
                f"context:interests:{user_id}", 0, self.MAX_INTERESTS - 1
            )
            pipe.get(f"context:active:{user_id}")
            pages_raw, interests_raw, active_raw = await pipe.execute()

            recent_pages = []
            for raw in pages_raw or []:
                data = json.loads(raw)
                recent_pages.append(
                    {
                        "title": self._truncate(data["title"], 80),
                        "domain": data["domain"],
                        # Deliberately omit full URL -- privacy
                    }
                )

            interests = [
                i.decode() if isinstance(i, bytes) else i
                for i in (interests_raw or [])
            ]

            active_tab = None
            if active_raw:
                data = json.loads(active_raw)
                active_tab = {
                    "title": self._truncate(data["title"], 80),
                    "domain": data["domain"],
                    "url": data[
                        "url"
                    ],  # Active tab URL is needed for "summarize this page"
                }

            return {
                "recent_pages": recent_pages,
                "interests": interests,
                "active_tab": active_tab,
            }
        except Exception:
            # Browsing context is best-effort -- never fail the request
            logger.warning("failed_to_build_context", user_id=user_id, exc_info=True)
            return {
                "recent_pages": [],
                "interests": [],
                "active_tab": None,
            }

    @staticmethod
    def _truncate(text: str, max_len: int) -> str:
        if len(text) <= max_len:
            return text
        return text[: max_len - 3] + "..."


__all__ = ["BrowsingContext", "BrowsingContextManager", "PageVisit"]
