"""
Feature Store - Real-time feature computation for ad targeting.

Computes and stores purchase intent scores in Redis based on browser telemetry events.
Scores decay over time via Redis TTL (24 hours).
"""

import re
from typing import Any

import redis
import structlog

log = structlog.get_logger()

# Redis key prefix for purchase intent scores.
_KEY_PREFIX = "feature:purchase_intent:"

# TTL for purchase intent scores (24 hours).
_SCORE_TTL_SECONDS = 86400

# Product-related keywords for search intent scoring.
_PRODUCT_KEYWORDS = re.compile(
    r"\b(buy|purchase|price|shop|order|deal|discount|review|compare|cheap|best|"
    r"sale|coupon|shipping|add to cart|checkout|product)\b",
    re.IGNORECASE,
)

# Shopping domains that indicate purchase intent.
_SHOPPING_DOMAINS = frozenset({
    "amazon.com",
    "ebay.com",
    "walmart.com",
    "target.com",
    "bestbuy.com",
    "etsy.com",
    "shopify.com",
    "aliexpress.com",
    "wayfair.com",
    "costco.com",
    "homedepot.com",
    "lowes.com",
    "macys.com",
    "nordstrom.com",
    "zappos.com",
    "newegg.com",
    "overstock.com",
})


class FeatureStore:
    """Manages real-time feature scores in Redis."""

    def __init__(self, redis_client: redis.Redis) -> None:
        self._redis = redis_client

    def update_purchase_intent(self, user_id: str, event: dict[str, Any]) -> None:
        """
        Update the purchase intent score for a user based on an event.

        Scoring rules:
        - page_view on a shopping domain: +1
        - search with product keywords: +2
        - ad (ad_click): +3

        The score is stored with a 24-hour TTL so it naturally decays.
        """
        delta = self._compute_score_delta(event)
        if delta <= 0:
            return

        key = f"{_KEY_PREFIX}{user_id}"

        try:
            # INCRBYFLOAT atomically increments the score.
            new_score = self._redis.incrbyfloat(key, delta)

            # Reset TTL on every update so active users keep their score.
            self._redis.expire(key, _SCORE_TTL_SECONDS)

            log.debug(
                "purchase_intent_updated",
                user_id=user_id,
                delta=delta,
                new_score=float(new_score),
                event_type=event.get("event_type"),
            )
        except redis.RedisError as e:
            # Feature store updates are best-effort; log and continue.
            log.warn(
                "feature_store_redis_error",
                error=str(e),
                user_id=user_id,
            )

    def get_score(self, user_id: str) -> float:
        """
        Get the current purchase intent score for a user.

        Returns 0.0 if no score exists or on error.
        """
        key = f"{_KEY_PREFIX}{user_id}"

        try:
            value = self._redis.get(key)
            if value is None:
                return 0.0
            return float(value)
        except (redis.RedisError, ValueError, TypeError) as e:
            log.warn("feature_store_get_error", error=str(e), user_id=user_id)
            return 0.0

    @staticmethod
    def _compute_score_delta(event: dict[str, Any]) -> float:
        """Compute the score delta for an event based on its type and content."""
        event_type = event.get("event_type", "")
        payload = event.get("payload", {})

        if not isinstance(payload, dict):
            payload = {}

        if event_type == "ad":
            # Ad interaction (click, impression, etc.) - strong purchase signal.
            return 3.0

        if event_type == "search":
            # Check if the search query contains product-related keywords.
            query = payload.get("query", "") or payload.get("search_query", "")
            if isinstance(query, str) and _PRODUCT_KEYWORDS.search(query):
                return 2.0
            return 0.0

        if event_type == "page_view":
            # Check if the page is on a shopping domain.
            url = (
                event.get("url", "")
                or payload.get("url", "")
                or payload.get("domain", "")
            )
            if isinstance(url, str) and _is_shopping_domain(url):
                return 1.0
            return 0.0

        return 0.0


def _is_shopping_domain(url: str) -> bool:
    """Check if a URL or domain string belongs to a known shopping domain."""
    url_lower = url.lower()
    for domain in _SHOPPING_DOMAINS:
        if domain in url_lower:
            return True
    return False
