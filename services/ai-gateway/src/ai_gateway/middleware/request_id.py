"""Request ID middleware for log correlation.

Generates a unique X-Request-Id for each request if not already present
in the incoming headers. Sets it on the response headers and on the
structlog context for correlated logging across the request lifecycle.
"""

from __future__ import annotations

import uuid

import structlog
from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint

logger = structlog.get_logger(__name__)


class RequestIdMiddleware(BaseHTTPMiddleware):
    """Middleware that ensures every request has a unique X-Request-Id.

    If the incoming request includes X-Request-Id (e.g., from a load balancer
    or upstream proxy), that value is used. Otherwise, a new UUID is generated.

    The request ID is:
      1. Stored on request.state.request_id for downstream access
      2. Added to the response as X-Request-Id header
      3. Bound to the structlog context for correlated logging
    """

    async def dispatch(
        self, request: Request, call_next: RequestResponseEndpoint
    ) -> Response:
        # Use existing request ID from header, or generate a new one
        request_id = request.headers.get("x-request-id")
        if not request_id:
            request_id = f"req_{uuid.uuid4().hex[:12]}"

        # Store on request state for downstream access
        request.state.request_id = request_id

        # Bind to structlog context for the duration of this request
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(
            request_id=request_id,
            method=request.method,
            path=request.url.path,
        )

        response = await call_next(request)

        # Always include request ID in the response
        response.headers["X-Request-Id"] = request_id

        return response


__all__ = ["RequestIdMiddleware"]
