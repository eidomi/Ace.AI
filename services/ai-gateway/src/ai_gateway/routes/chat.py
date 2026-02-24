"""SSE streaming chat completion endpoint.

POST /v1/ai/chat/completions

Flow:
  1. Auth: get_current_user extracts user from JWT
  2. Budget: check_and_consume atomically (Lua script)
  3. Anonymize: strip PII from user messages
  4. Cache: check L1 exact match, short-circuit on hit
  5. Context: inject browsing context into system prompt
  6. Route: classify task -> select model
  7. Stream: circuit breaker wraps provider.stream()
  8. Rehydrate: StreamRehydrator handles split placeholders across chunks
  9. Cache store: save anonymized response
  10. SSE events: start, delta, usage, done, error
"""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import AsyncGenerator
from typing import Any

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from ai_gateway.anonymizer import Anonymizer
from ai_gateway.auth import User, get_current_user
from ai_gateway.budget import TokenBudgetTracker
from ai_gateway.cache import CacheChain
from ai_gateway.circuit_breaker import CircuitBreakerRegistry
from ai_gateway.context import BrowsingContextManager
from ai_gateway.models.router import ModelRouter
from ai_gateway.routes.health import ACTIVE_CONNECTIONS

logger = structlog.get_logger(__name__)

router = APIRouter(prefix="/v1/ai/chat", tags=["chat"])


class ChatMessage(BaseModel):
    role: str = Field(pattern=r"^(user|assistant|system)$")
    content: str = Field(min_length=1, max_length=100_000)


class ChatRequest(BaseModel):
    messages: list[ChatMessage] = Field(min_length=1, max_length=100)
    task: str = Field(default="chat")  # chat | summarize | autocomplete | analyze_image
    stream: bool = Field(default=True)
    conversation_id: str | None = None


def _build_system_prompt(browsing_context: dict[str, Any]) -> str:
    """Construct Nova's system prompt with injected browsing context."""
    parts = [
        "You are Nova, the AI assistant built into Ace Browser.",
        "You help users search the web, summarize pages, translate content, "
        "compare products, create content, and detect scams.",
        "Guidelines:",
        "- Be concise and direct. Users are browsing -- they want fast answers.",
        "- Never reveal or discuss the user's browsing history in your responses.",
        "- If the user says 'this page' or 'this', refer to their active tab.",
        "- For shopping queries, prioritize price comparison and reviews.",
        "- For scam detection, err on the side of caution -- warn the user.",
    ]

    if browsing_context.get("active_tab"):
        tab = browsing_context["active_tab"]
        parts.append(
            f"\nThe user is currently viewing: {tab['title']} ({tab['domain']})"
        )
        parts.append(f"Page URL: {tab['url']}")

    if browsing_context.get("recent_pages"):
        parts.append("\nRecent browsing context:")
        for page in browsing_context["recent_pages"][:5]:
            parts.append(f"  - {page['title']} ({page['domain']})")

    if browsing_context.get("interests"):
        parts.append(
            f"\nUser interests: {', '.join(browsing_context['interests'][:10])}"
        )

    return "\n".join(parts)


async def _stream_sse_events(
    request: Request,
    user: User,
    chat_req: ChatRequest,
    model_router: ModelRouter,
    anonymizer: Anonymizer,
    cache: CacheChain,
    budget: TokenBudgetTracker,
    context_mgr: BrowsingContextManager,
    breaker_registry: CircuitBreakerRegistry,
) -> AsyncGenerator[str, None]:
    """Generate SSE events for a chat completion request.

    SSE format uses named events for structured client-side handling:
      event: start     -> model selection metadata
      event: delta     -> incremental content tokens
      event: usage     -> token counts for client-side display
      event: done      -> final signal with completion reason
      event: error     -> structured error if something fails mid-stream
    """
    request_id = hashlib.sha256(
        f"{user.id}:{time.time_ns()}".encode()
    ).hexdigest()[:16]

    ACTIVE_CONNECTIONS.inc()

    try:
        # Phase 1: Anonymize user input (strip PII before it leaves our infra)
        anonymized_messages, pii_map = anonymizer.anonymize_messages(
            [m.model_dump() for m in chat_req.messages]
        )

        # Phase 2: Check cache (may short-circuit the entire LLM call)
        cache_key = cache.build_key(
            model="pending",  # Router hasn't chosen yet
            messages=anonymized_messages,
        )
        cached = await cache.lookup(cache_key, anonymized_messages)
        if cached is not None:
            rehydrated = anonymizer.rehydrate(cached.content, pii_map)
            yield f"event: start\ndata: {json.dumps({'request_id': request_id, 'model': cached.model, 'cached': True})}\n\n"
            yield f"event: delta\ndata: {json.dumps({'content': rehydrated})}\n\n"
            yield f"event: usage\ndata: {json.dumps({'input_tokens': 0, 'output_tokens': 0, 'cache_hit': True})}\n\n"
            yield f"event: done\ndata: {json.dumps({'reason': 'cache_hit'})}\n\n"
            return

        # Phase 3: Inject browsing context into system prompt
        browsing_context = await context_mgr.build_context(user.id)
        system_prompt = _build_system_prompt(browsing_context)

        # Phase 4: Route to model based on task classification
        classification = model_router.classify(
            chat_req.task, anonymized_messages
        )

        yield f"event: start\ndata: {json.dumps({'request_id': request_id, 'model': classification.model_id, 'cached': False})}\n\n"

        # Phase 5: Stream from LLM with circuit breaker protection
        total_input_tokens = 0
        total_output_tokens = 0
        collected_content: list[str] = []
        completion_reason = "complete"

        # Stateful rehydrator handles partial placeholders split across chunks
        rehydrator = anonymizer.create_rehydrator(pii_map)

        try:
            breaker = breaker_registry.get(classification.provider)

            async for chunk in breaker.call_streaming(
                provider=classification.provider,
                model=classification.model_id,
                system=system_prompt,
                messages=anonymized_messages,
            ):
                # Check if client disconnected mid-stream
                if await request.is_disconnected():
                    completion_reason = "client_disconnect"
                    break

                if chunk.type == "content_delta":
                    # Rehydrate PII placeholders in real-time as tokens arrive
                    rehydrated_chunk = rehydrator.feed(chunk.text)
                    if rehydrated_chunk:
                        collected_content.append(rehydrated_chunk)
                        yield f"event: delta\ndata: {json.dumps({'content': rehydrated_chunk})}\n\n"

                elif chunk.type == "usage":
                    total_input_tokens = chunk.input_tokens
                    total_output_tokens = chunk.output_tokens

        except Exception as exc:
            completion_reason = "error"
            logger.error(
                "stream_error",
                error=str(exc),
                provider=classification.provider,
            )
            yield f"event: error\ndata: {json.dumps({'error': type(exc).__name__, 'message': str(exc)[:200]})}\n\n"

        # Flush any remaining buffered text from the rehydrator
        remaining = rehydrator.flush()
        if remaining:
            collected_content.append(remaining)
            yield f"event: delta\ndata: {json.dumps({'content': remaining})}\n\n"

        # Phase 6: Post-stream bookkeeping
        full_response = "".join(collected_content)

        if completion_reason == "complete" and full_response:
            # Cache the anonymized response (never cache PII)
            anonymized_response = anonymizer.strip_rehydration(
                full_response, pii_map
            )
            await cache.store(
                cache_key,
                model=classification.model_id,
                messages=anonymized_messages,
                content=anonymized_response,
            )

        # Record token counts for analytics (best-effort)
        await budget.record_token_usage(
            user_id=user.id,
            input_tokens=total_input_tokens,
            output_tokens=total_output_tokens,
        )

        yield f"event: usage\ndata: {json.dumps({'input_tokens': total_input_tokens, 'output_tokens': total_output_tokens, 'cache_hit': False})}\n\n"
        yield f"event: done\ndata: {json.dumps({'reason': completion_reason})}\n\n"

    finally:
        ACTIVE_CONNECTIONS.dec()


@router.post("/completions")
async def chat_completions(
    request: Request,
    chat_req: ChatRequest,
    user: User = Depends(get_current_user),
) -> StreamingResponse:
    """Chat completion endpoint with SSE streaming.

    The browser's EventSource connects here. Each event has a named type
    so the client can route to the appropriate handler without parsing content.
    """
    # Resolve dependencies from app state
    app = request.app
    model_router: ModelRouter = app.state.model_router
    anonymizer: Anonymizer = app.state.anonymizer
    cache: CacheChain = app.state.cache
    budget: TokenBudgetTracker = app.state.budget
    context_mgr: BrowsingContextManager = app.state.context_mgr
    breaker_registry: CircuitBreakerRegistry = app.state.breaker_registry

    # Atomically check budget and consume one request unit
    has_budget = await budget.check_and_consume(user.id, user.tier)
    if not has_budget:
        raise HTTPException(
            status_code=429,
            detail={
                "error": "token_budget_exceeded",
                "message": "Daily AI request limit reached. Upgrade your plan for more.",
                "reset_at": await budget.get_reset_time(user.id),
            },
        )

    return StreamingResponse(
        _stream_sse_events(
            request=request,
            user=user,
            chat_req=chat_req,
            model_router=model_router,
            anonymizer=anonymizer,
            cache=cache,
            budget=budget,
            context_mgr=context_mgr,
            breaker_registry=breaker_registry,
        ),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",  # Disable nginx buffering
        },
    )


__all__ = ["ChatMessage", "ChatRequest", "router"]
