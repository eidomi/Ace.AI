"""Conversation listing endpoint.

GET /v1/ai/conversations -- List user's conversations from MySQL
with cursor-based pagination.
"""

from __future__ import annotations

import base64
import json
from typing import Any

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, Request

from ai_gateway.auth import User, get_current_user
from ai_gateway.response import success_response

logger = structlog.get_logger(__name__)

router = APIRouter(prefix="/v1/ai", tags=["conversations"])


def encode_cursor(last_item: dict[str, Any]) -> str:
    """Encode pagination cursor as URL-safe base64.

    The cursor is opaque to the client -- they should never parse it.
    We include only the primary sort key (id) to keep it small.
    """
    payload = json.dumps({"id": last_item["id"]}, separators=(",", ":"))
    return base64.urlsafe_b64encode(payload.encode()).decode().rstrip("=")


def decode_cursor(cursor: str) -> dict[str, Any]:
    """Decode pagination cursor from URL-safe base64.

    Raises ValueError on tampered or malformed cursors.
    """
    # Re-add padding (base64 requires it, but we strip for URL cleanliness)
    padded = cursor + "=" * (4 - len(cursor) % 4)
    try:
        payload = base64.urlsafe_b64decode(padded).decode()
        data = json.loads(payload)
    except (ValueError, json.JSONDecodeError) as e:
        raise ValueError(f"Invalid cursor format: {e}") from e

    if "id" not in data:
        raise ValueError("Cursor missing required 'id' field")

    return data


@router.get("/conversations")
async def list_conversations(
    request: Request,
    user: User = Depends(get_current_user),
    cursor: str | None = Query(None, description="Pagination cursor from previous response"),
    limit: int = Query(20, ge=1, le=100, description="Number of results per page"),
) -> dict:
    """List user's AI conversations with cursor-based pagination.

    Returns conversations in reverse chronological order (newest first).
    Uses cursor-based pagination for stable results under concurrent writes.
    """
    db_pool = getattr(request.app.state, "db_pool", None)

    if db_pool is None:
        # No database configured -- return empty result for POC
        logger.warning("no_database_configured", endpoint="list_conversations")
        return success_response(
            data=[],
            request_id=getattr(request.state, "request_id", ""),
            has_more=False,
        )

    try:
        # Fetch one extra row to determine has_more
        fetch_limit = limit + 1

        async with db_pool.acquire() as conn:
            async with conn.cursor() as cur:
                if cursor:
                    try:
                        decoded = decode_cursor(cursor)
                        cursor_id = decoded["id"]
                    except ValueError as e:
                        raise HTTPException(
                            status_code=400,
                            detail={"error": "invalid_cursor", "message": str(e)},
                        )

                    await cur.execute(
                        """
                        SELECT id, title, model, total_tokens, created_at, updated_at
                        FROM ai_conversations
                        WHERE user_id = %s AND id < %s
                        ORDER BY id DESC
                        LIMIT %s
                        """,
                        (user.id, cursor_id, fetch_limit),
                    )
                else:
                    await cur.execute(
                        """
                        SELECT id, title, model, total_tokens, created_at, updated_at
                        FROM ai_conversations
                        WHERE user_id = %s
                        ORDER BY id DESC
                        LIMIT %s
                        """,
                        (user.id, fetch_limit),
                    )

                rows = await cur.fetchall()

        # Determine if there are more results
        has_more = len(rows) > limit
        if has_more:
            rows = rows[:limit]

        conversations = []
        for row in rows:
            conversations.append(
                {
                    "id": row[0],
                    "title": row[1],
                    "model": row[2],
                    "total_tokens": row[3],
                    "created_at": row[4].isoformat() if row[4] else None,
                    "updated_at": row[5].isoformat() if row[5] else None,
                }
            )

        next_cursor = None
        if has_more and conversations:
            next_cursor = encode_cursor(conversations[-1])

        return success_response(
            data=conversations,
            request_id=getattr(request.state, "request_id", ""),
            next_cursor=next_cursor,
            has_more=has_more,
        )

    except HTTPException:
        raise
    except Exception as exc:
        logger.error("list_conversations_error", error=str(exc), exc_info=True)
        raise HTTPException(
            status_code=500,
            detail={"error": "internal_error", "message": "Failed to list conversations"},
        )


__all__ = ["decode_cursor", "encode_cursor", "router"]
