"""Standardized API response envelopes.

All API responses follow a consistent structure:
  Success: {"data": ..., "meta": {"request_id": ..., "timestamp": ...}}
  Error:   {"error": {"code": ..., "message": ...}, "meta": {...}}
"""

from __future__ import annotations

import time
from typing import Any


def success_response(
    data: Any,
    *,
    request_id: str = "",
    next_cursor: str | None = None,
    has_more: bool | None = None,
) -> dict[str, Any]:
    """Build a success response envelope.

    Args:
        data: The response payload (dict, list, or scalar).
        request_id: Unique request identifier for log correlation.
        next_cursor: Pagination cursor for list endpoints.
        has_more: Whether more results exist beyond this page.
    """
    meta: dict[str, Any] = {
        "request_id": request_id,
        "timestamp": time.time(),
    }
    if next_cursor is not None:
        meta["next_cursor"] = next_cursor
    if has_more is not None:
        meta["has_more"] = has_more

    return {"data": data, "meta": meta}


def error_response(
    code: str,
    message: str,
    *,
    request_id: str = "",
    status_code: int = 500,
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build an error response envelope.

    Args:
        code: Machine-readable error code (e.g., "token_budget_exceeded").
        message: Human-readable error description.
        request_id: Unique request identifier for log correlation.
        status_code: HTTP status code (included in body for client convenience).
        details: Optional additional error context.
    """
    error_body: dict[str, Any] = {
        "code": code,
        "message": message,
        "status_code": status_code,
    }
    if details:
        error_body["details"] = details

    return {
        "error": error_body,
        "meta": {
            "request_id": request_id,
            "timestamp": time.time(),
        },
    }


__all__ = ["success_response", "error_response"]
