#!/usr/bin/env python3
"""Seed test data for Ace Browser Backend POC demo."""

import json
import os
import time
import redis

REDIS_URL = os.environ.get("REDIS_URL", "redis://localhost:6379")


def seed_browsing_context(r: redis.Redis, user_id: str) -> None:
    """Seed browsing context for a demo user."""
    pages = [
        {"url": "https://amazon.com/dp/B0CL5KNB9M", "title": "MacBook Pro 14\" M3 Pro", "domain": "amazon.com", "category": "shopping", "timestamp": time.time() - 300},
        {"url": "https://rtings.com/laptop/reviews/best", "title": "Best Laptops 2026", "domain": "rtings.com", "category": "research", "timestamp": time.time() - 600},
        {"url": "https://news.ycombinator.com", "title": "Hacker News", "domain": "news.ycombinator.com", "category": "news", "timestamp": time.time() - 900},
        {"url": "https://github.com/anthropics/anthropic-sdk-python", "title": "Anthropic Python SDK", "domain": "github.com", "category": "development", "timestamp": time.time() - 1200},
        {"url": "https://docs.python.org/3/library/asyncio.html", "title": "asyncio — Asynchronous I/O", "domain": "docs.python.org", "category": "development", "timestamp": time.time() - 1500},
    ]

    # Seed recent pages
    key = f"context:pages:{user_id}"
    r.delete(key)
    for page in pages:
        r.lpush(key, json.dumps(page))
    r.expire(key, 86400)

    # Seed interests
    interest_key = f"context:interests:{user_id}"
    r.delete(interest_key)
    interests = {
        "shopping": time.time() - 100,
        "development": time.time() - 500,
        "news": time.time() - 800,
        "research": time.time() - 1000,
    }
    r.zadd(interest_key, interests)
    r.expire(interest_key, 7 * 86400)

    # Seed active tab
    active_key = f"context:active:{user_id}"
    r.setex(active_key, 3600, json.dumps({
        "url": "https://amazon.com/dp/B0CL5KNB9M",
        "title": "MacBook Pro 14\" M3 Pro",
        "domain": "amazon.com",
        "timestamp": time.time(),
    }))

    print(f"  Seeded browsing context for {user_id}: {len(pages)} pages, {len(interests)} interests")


def seed_feature_store(r: redis.Redis, user_id: str) -> None:
    """Seed feature store scores for demo."""
    r.setex(f"feature:purchase_intent:{user_id}", 86400, "7.5")
    print(f"  Seeded feature store for {user_id}: purchase_intent=7.5")


def main() -> None:
    print("Seeding Ace Browser POC data...")
    print(f"  Redis: {REDIS_URL}")

    r = redis.from_url(REDIS_URL, decode_responses=True)
    r.ping()
    print("  Redis connected")

    # Demo user (matches the one created by demo.sh)
    demo_user_id = "demo-user-001"
    seed_browsing_context(r, demo_user_id)
    seed_feature_store(r, demo_user_id)

    # Additional test users
    for i in range(1, 4):
        user_id = f"test-user-{i:03d}"
        seed_browsing_context(r, user_id)
        seed_feature_store(r, user_id)

    print("\nSeed complete!")


if __name__ == "__main__":
    main()
