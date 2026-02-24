"""AI Gateway -- FastAPI application entry point.

Lifespan manages Redis and MySQL connection pools.
Middleware stack: RequestId -> RateLimit -> CORS.
Routes: health, chat, conversations.
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import AsyncGenerator

import redis.asyncio as aioredis
import structlog
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from ai_gateway.anonymizer import Anonymizer
from ai_gateway.budget import TokenBudgetTracker
from ai_gateway.cache import CacheChain
from ai_gateway.circuit_breaker import CircuitBreakerRegistry
from ai_gateway.config import settings
from ai_gateway.context import BrowsingContextManager
from ai_gateway.middleware.rate_limit import RateLimitMiddleware
from ai_gateway.middleware.request_id import RequestIdMiddleware
from ai_gateway.models.providers import create_provider
from ai_gateway.models.router import ModelRouter, Provider
from ai_gateway.routes import chat, conversations, health


def _configure_logging() -> None:
    """Configure structlog for JSON output in production, pretty in dev."""
    processors = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.filter_by_level,
        structlog.stdlib.add_logger_name,
        structlog.stdlib.add_log_level,
        structlog.processors.TimeStamper(fmt="iso"),
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
    ]

    if settings.is_dev:
        processors.append(structlog.dev.ConsoleRenderer())
    else:
        processors.append(structlog.processors.JSONRenderer())

    structlog.configure(
        processors=processors,
        wrapper_class=structlog.stdlib.BoundLogger,
        context_class=dict,
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=True,
    )

    # Set stdlib logging level to match config
    logging.basicConfig(
        format="%(message)s",
        level=getattr(logging, settings.log_level.upper(), logging.INFO),
    )


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Application lifespan: initialize and teardown shared resources.

    Sets up:
      - Redis connection pool
      - MySQL connection pool (optional, best-effort)
      - Model router, anonymizer, cache, budget tracker
      - Circuit breaker registry with provider clients
      - Browsing context manager
    """
    logger = structlog.get_logger("lifespan")
    logger.info("starting_ai_gateway", environment=settings.environment)

    # --- Redis ---
    redis_client = aioredis.from_url(
        settings.redis_url,
        decode_responses=False,
        max_connections=50,
    )
    try:
        await redis_client.ping()
        logger.info("redis_connected", url=settings.redis_url.split("@")[-1])
    except Exception as exc:
        logger.error("redis_connection_failed", error=str(exc))
        # Continue anyway -- health endpoint will report degraded

    app.state.redis = redis_client

    # --- MySQL (optional for POC) ---
    db_pool = None
    if settings.database_url and not settings.database_url.startswith("mysql+aiomysql://root:root@localhost"):
        try:
            import aiomysql
            from urllib.parse import urlparse

            parsed = urlparse(settings.database_url.replace("mysql+aiomysql://", "mysql://"))
            db_pool = await aiomysql.create_pool(
                host=parsed.hostname or "localhost",
                port=parsed.port or 3306,
                user=parsed.username or "root",
                password=parsed.password or "",
                db=parsed.path.lstrip("/") or "ace",
                minsize=2,
                maxsize=10,
                autocommit=True,
            )
            logger.info("mysql_connected", host=parsed.hostname)
        except Exception as exc:
            logger.warning("mysql_connection_failed", error=str(exc))
    else:
        logger.info("mysql_skipped", reason="using default localhost URL")

    app.state.db_pool = db_pool

    # --- Domain services ---
    model_router = ModelRouter()
    app.state.model_router = model_router

    app.state.anonymizer = Anonymizer()

    app.state.cache = CacheChain(
        redis_client=redis_client,
        l1_ttl=settings.cache_l1_ttl_seconds,
    )

    app.state.budget = TokenBudgetTracker(redis_client=redis_client)

    app.state.context_mgr = BrowsingContextManager(redis_client=redis_client)

    # --- Circuit breaker + providers ---
    breaker_registry = CircuitBreakerRegistry(model_router=model_router)

    # Register the Anthropic (or mock) provider
    provider = create_provider()
    breaker_registry.register_client(Provider.ANTHROPIC, provider)

    app.state.breaker_registry = breaker_registry
    app.state.provider = provider

    logger.info("ai_gateway_ready")

    yield

    # --- Teardown ---
    logger.info("shutting_down_ai_gateway")

    if hasattr(provider, "close"):
        await provider.close()

    if db_pool is not None:
        db_pool.close()
        await db_pool.wait_closed()

    await redis_client.aclose()

    logger.info("ai_gateway_shutdown_complete")


def create_app() -> FastAPI:
    """Create and configure the FastAPI application."""
    _configure_logging()

    app = FastAPI(
        title="Ace AI Gateway",
        description="LLM proxy with SSE streaming, caching, budgets, and circuit breaking",
        version="0.1.0",
        lifespan=lifespan,
        docs_url="/internal/docs" if settings.is_dev else None,
        redoc_url="/internal/redoc" if settings.is_dev else None,
    )

    # --- Middleware (order matters: first added = outermost) ---

    # CORS -- must be outermost to handle preflight requests
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "https://ace.arpeely.com",
            "chrome-extension://*",
            "http://localhost:3000",
            "http://localhost:8080",
        ],
        allow_credentials=True,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Request-Id"],
        expose_headers=[
            "X-Request-Id",
            "X-RateLimit-Limit",
            "X-RateLimit-Remaining",
            "X-RateLimit-Reset",
        ],
    )

    # Request ID -- generates/propagates X-Request-Id
    app.add_middleware(RequestIdMiddleware)

    # Note: RateLimitMiddleware is added after lifespan creates the Redis client.
    # We use a startup event hook via the lifespan to wire it up.

    # --- Routes ---
    app.include_router(health.router)
    app.include_router(chat.router)
    app.include_router(conversations.router)

    @app.on_event("startup")
    async def _wire_rate_limiter():
        """Wire rate limit middleware after Redis is available."""
        app.add_middleware(
            RateLimitMiddleware,
            redis_client=app.state.redis,
            default_max_requests=settings.rate_limit_max_requests,
            default_window_seconds=settings.rate_limit_window_seconds,
        )

    return app


# The app instance -- imported by uvicorn
app = create_app()

__all__ = ["app", "create_app"]
