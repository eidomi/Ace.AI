"""Health check and metrics endpoints.

/internal/health -- Checks Redis connectivity, returns uptime.
/internal/metrics -- Prometheus metrics endpoint for scraping.
"""

from __future__ import annotations

import time

import structlog
from fastapi import APIRouter, Request, Response
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
)

from ai_gateway.response import error_response, success_response

logger = structlog.get_logger(__name__)

router = APIRouter(prefix="/internal", tags=["internal"])

# --- Prometheus metrics ---

REGISTRY = CollectorRegistry(auto_describe=True)

REQUEST_COUNT = Counter(
    "ai_gateway_requests_total",
    "Total HTTP requests",
    ["method", "endpoint", "status"],
    registry=REGISTRY,
)

REQUEST_LATENCY = Histogram(
    "ai_gateway_request_duration_seconds",
    "Request latency in seconds",
    ["method", "endpoint"],
    registry=REGISTRY,
)

ACTIVE_CONNECTIONS = Gauge(
    "ai_gateway_active_sse_connections",
    "Number of active SSE streaming connections",
    registry=REGISTRY,
)

CACHE_HITS = Counter(
    "ai_gateway_cache_hits_total",
    "Cache hits by tier",
    ["tier"],
    registry=REGISTRY,
)

CIRCUIT_BREAKER_STATE = Gauge(
    "ai_gateway_circuit_breaker_state",
    "Circuit breaker state (0=closed, 1=open, 2=half_open)",
    ["provider"],
    registry=REGISTRY,
)

LLM_TOKENS = Counter(
    "ai_gateway_llm_tokens_total",
    "Total LLM tokens consumed",
    ["direction", "provider"],  # direction: input|output
    registry=REGISTRY,
)

# Track service start time for uptime calculation
_start_time: float = time.time()


@router.get("/health")
async def health_check(request: Request) -> dict:
    """Health check endpoint.

    Verifies Redis connectivity and returns service uptime.
    Used by Kubernetes liveness/readiness probes and Docker HEALTHCHECK.
    """
    redis_ok = False
    redis_latency_ms = 0.0

    try:
        redis_client = request.app.state.redis
        start = time.monotonic()
        await redis_client.ping()
        redis_latency_ms = (time.monotonic() - start) * 1000
        redis_ok = True
    except Exception as exc:
        logger.warning("health_check_redis_failed", error=str(exc))

    uptime_seconds = time.time() - _start_time

    status = "healthy" if redis_ok else "degraded"
    status_code = 200 if redis_ok else 503

    data = {
        "status": status,
        "uptime_seconds": round(uptime_seconds, 1),
        "redis": {
            "connected": redis_ok,
            "latency_ms": round(redis_latency_ms, 2),
        },
        "version": "0.1.0",
    }

    if status_code != 200:
        return Response(
            content=str(error_response("health_degraded", "Redis unavailable")),
            status_code=status_code,
            media_type="application/json",
        )

    return success_response(data)


@router.get("/metrics")
async def metrics_endpoint() -> Response:
    """Prometheus metrics endpoint.

    Returns metrics in Prometheus text exposition format.
    Scraped by Prometheus via the pod annotation:
      prometheus.io/path: "/internal/metrics"
    """
    return Response(
        content=generate_latest(REGISTRY),
        media_type=CONTENT_TYPE_LATEST,
    )


__all__ = [
    "ACTIVE_CONNECTIONS",
    "CACHE_HITS",
    "CIRCUIT_BREAKER_STATE",
    "LLM_TOKENS",
    "REGISTRY",
    "REQUEST_COUNT",
    "REQUEST_LATENCY",
    "router",
]
