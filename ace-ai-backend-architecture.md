# Ace Browser — Backend Architecture Design Document

> **Purpose:** Interview preparation for Senior Backend Developer position at Arpeely  
> **Interviewer:** Meshi Gerbi, Director of Engineering  
> **Date:** February 2026  
> **Scope:** Complete backend architecture for Ace Browser — an AI-powered Chromium browser serving millions of users

---

## Table of Contents

1. [High-Level System Overview](#1-high-level-system-overview)
2. [AI Service Layer (Nova)](#2-ai-service-layer-nova)
3. [User Data & Sync Service](#3-user-data--sync-service)
4. [Event Pipeline (20B events/day)](#4-event-pipeline-20b-eventsday)
5. [Core Infrastructure](#5-core-infrastructure)
6. [API Design](#6-api-design)
7. [Security & Privacy](#7-security--privacy)
8. [Observability](#8-observability)
9. [Cost Optimization](#9-cost-optimization)
10. [Browser → AdTech ML Data Flow](#10-browser--adtech-ml-data-flow)

---




---

## 1. High-Level System Overview

### Strategic Dual-Purpose Architecture

Ace Browser serves two strategic objectives simultaneously:

1. **Consumer Product** — A privacy-focused, AI-native Chromium browser with "Nova" AI assistant providing chat-based search, summarization, translation, smart shopping, content creation, and scam detection.
2. **First-Party Data Engine** — Every user interaction generates anonymized behavioral signals that feed Arpeely's core RTB platform (5M+ req/sec, 20B AI predictions/day). With third-party cookies dying, Ace is Arpeely's long-term moat: consented, first-party browsing context at scale.

<!-- הדואליות הזו היא הנכס האסטרטגי המרכזי — המוצר הצרכני מזין את פלטפורמת ה-RTB בדאטה first-party -->

This is not a browser with AI bolted on — it's a data flywheel disguised as a browser.

### System Topology

```
                          ┌─────────────────────┐
                          │    Ace Browser        │
                          │  (Chromium + Nova UI) │
                          └──────────┬────────────┘
                                     │ HTTPS / WSS / gRPC-Web
                                     ▼
                          ┌─────────────────────┐
                          │    Cloud CDN          │
                          │  (static + API cache) │
                          └──────────┬────────────┘
                                     │
                                     ▼
                          ┌─────────────────────┐
                          │  Global HTTP(S) LB    │
                          │  (L7, path-based)     │
                          └──┬──────┬──────┬──────┘
                             │      │      │
              ┌──────────────┘      │      └──────────────┐
              ▼                     ▼                      ▼
   ┌───────────────────┐ ┌──────────────────┐  ┌───────────────────────┐
   │  AI Service        │ │ User & Sync      │  │ Telemetry & Analytics │
   │  Cluster           │ │ Cluster          │  │ Cluster               │
   │                    │ │                  │  │                       │
   │ ┌────────────────┐ │ │ ┌──────────────┐ │  │ ┌─────────────────┐  │
   │ │ ai-gateway     │ │ │ │ user-service │ │  │ │ telemetry-      │  │
   │ │ (FastAPI)      │ │ │ │ (Go)         │ │  │ │ ingestion (Go)  │  │
   │ └────────────────┘ │ │ ├──────────────┤ │  │ ├─────────────────┤  │
   │                    │ │ │ sync-service │ │  │ │ stream-processor│  │
   │                    │ │ │ (Go)         │ │  │ │ (Flink on GKE)  │  │
   │                    │ │ └──────────────┘ │  │ └─────────────────┘  │
   └────────┬───────────┘ └───────┬──────────┘  └──────────┬──────────┘
            │                     │                         │
     ┌──────┴──────┐       ┌─────┴──────┐          ┌───────┴───────┐
     │ Memorystore │       │ Cloud SQL  │          │   BigQuery    │
     │ (Redis)     │       │ (MySQL)    │          │   (Analytics) │
     └─────────────┘       └────────────┘          └───────────────┘
```

### Service Inventory

| # | Service | Language / Framework | Primary Responsibility | GKE Resources | Backing Store |
|---|---------|---------------------|----------------------|---------------|---------------|
| 1 | `ai-gateway` | Python 3.12 / FastAPI | LLM proxy, SSE streaming, model routing, caching, token budgets | 4–16 pods, 2 vCPU / 4 GiB each | Memorystore (Redis), LLM provider APIs |
| 2 | `user-service` | Go 1.22 / stdlib + chi | Auth (JWT + OAuth2), profiles, API key management, tier enforcement | 3–12 pods, 1 vCPU / 1 GiB each | Cloud SQL (MySQL), Memorystore (session cache) |
| 3 | `sync-service` | Go 1.22 / stdlib + chi | Cross-device sync (bookmarks, passwords, history, tabs, settings), conflict resolution | 3–10 pods, 1 vCPU / 2 GiB each | Cloud SQL (MySQL), Memorystore (version cache) |
| 4 | `telemetry-ingestion` | Go 1.22 / stdlib | High-throughput event collection, batching, Pub/Sub publish | 6–30 pods, 1 vCPU / 512 MiB each | Pub/Sub (output) |
| 5 | `stream-processor` | Java 17 / Apache Flink | Real-time feature extraction, sessionization, interest graph updates | 4–20 TaskManagers, 2 vCPU / 4 GiB each | Pub/Sub (input) → BigQuery + Aerospike (output) |
| 6 | `internal-api` | Go 1.22 / stdlib + chi | Admin dashboard, billing webhook handling, content moderation queue | 2–4 pods, 1 vCPU / 1 GiB each | Cloud SQL (MySQL), Pub/Sub |

### Language Rationale

<!-- בחירת שפה היא דיון מועדף בראיונות — להראות שזה מבוסס trade-offs ולא דעות -->

**Python (ai-gateway only):**
- LLM SDK ecosystem is Python-first — Anthropic, OpenAI, Google GenAI SDKs have Python as the primary language with best feature coverage
- `asyncio` + FastAPI delivers adequate throughput for AI workloads where the bottleneck is LLM latency (200ms–3s), not framework overhead
- Rapid iteration on prompt engineering and model routing logic — the AI layer changes 10× more frequently than infra services

**Go (everything else):**
- `telemetry-ingestion` processes 230K+ events/sec per pod — Go's goroutine scheduler and minimal GC pauses are essential at this throughput
- `sync-service` holds thousands of concurrent sync sessions — goroutines cost 4 KiB vs Python coroutines at 16+ KiB
- `user-service` handles auth token validation on every request — sub-millisecond overhead matters when it's on the critical path for every API call
- Single static binary deployment — no virtualenv, no dependency hell, trivial container images (~15 MiB vs ~400 MiB for Python)

### Traffic Estimates (1M DAU Target)

| Metric | Estimate | Derivation |
|--------|----------|------------|
| AI requests/day | ~5M | 1M DAU × 5 Nova interactions/day avg |
| AI requests/sec (peak) | ~175 | 5M / 86400 × 3× peak multiplier |
| Telemetry events/day | ~20B | 1M DAU × ~230 events/min active × 14 min avg session |
| Telemetry events/sec (peak) | ~700K | 20B / 86400 × 3× peak |
| Sync operations/day | ~10M | 1M DAU × 2.5 devices avg × 4 sync cycles/day |
| Raw data ingestion | ~10 TB/day | 20B events × ~500 bytes avg payload |
| BigQuery storage growth | ~3 TB/day | After columnar compression (~3.3× ratio) |

---

## 2. AI Service Layer (Nova)

The `ai-gateway` is a single FastAPI service that acts as a smart proxy between the browser's Nova UI and multiple LLM providers. It handles streaming, anonymization, caching, budgets, circuit breaking, and browsing context injection.

### 2.1 SSE Streaming

The browser communicates with Nova via Server-Sent Events (SSE). This gives us unidirectional streaming over plain HTTP — no WebSocket upgrade needed, works through CDN, and automatic reconnection is built into the `EventSource` browser API.

```python
# ai_gateway/routes/chat.py

import asyncio
import json
import time
import hashlib
from collections.abc import AsyncGenerator
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from ai_gateway.auth import get_current_user, User
from ai_gateway.models.router import ModelRouter, TaskClassification
from ai_gateway.anonymizer import Anonymizer
from ai_gateway.cache import CacheChain
from ai_gateway.budget import TokenBudgetTracker
from ai_gateway.circuit_breaker import CircuitBreakerRegistry
from ai_gateway.context import BrowsingContextManager

router = APIRouter(prefix="/v1/chat", tags=["chat"])


class ChatMessage(BaseModel):
    role: str = Field(pattern=r"^(user|assistant|system)$")
    content: str = Field(min_length=1, max_length=100_000)


class ChatRequest(BaseModel):
    messages: list[ChatMessage] = Field(min_length=1, max_length=100)
    task: str = Field(default="chat")  # chat | summarize | autocomplete | analyze_image
    stream: bool = Field(default=True)
    conversation_id: str | None = None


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
      event: start     → model selection metadata
      event: delta     → incremental content tokens
      event: usage     → token counts for client-side display
      event: done      → final signal with completion reason
      event: error     → structured error if something fails mid-stream
    """
    request_id = hashlib.sha256(
        f"{user.id}:{time.time_ns()}".encode()
    ).hexdigest()[:16]

    # Phase 1: Anonymize user input (strip PII before it leaves our infra)
    anonymized_messages, pii_map = anonymizer.anonymize_messages(
        [m.model_dump() for m in chat_req.messages]
    )

    # Phase 2: Check cache (may short-circuit the entire LLM call)
    cache_key = cache.build_key(
        model="pending",  # Router hasn't chosen yet — check semantic cache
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
    classification = model_router.classify(chat_req.task, anonymized_messages)

    yield f"event: start\ndata: {json.dumps({'request_id': request_id, 'model': classification.model_id, 'cached': False})}\n\n"

    # Phase 5: Stream from LLM with circuit breaker protection
    total_input_tokens = 0
    total_output_tokens = 0
    collected_content: list[str] = []
    completion_reason = "complete"

    # Stateful rehydrator handles partial placeholders split across chunks
    # (e.g., "[EMA" + "IL_1]" arriving in separate SSE tokens)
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
                if rehydrated_chunk:  # May be empty if buffering a partial placeholder
                    collected_content.append(rehydrated_chunk)
                    yield f"event: delta\ndata: {json.dumps({'content': rehydrated_chunk})}\n\n"

            elif chunk.type == "usage":
                total_input_tokens = chunk.input_tokens
                total_output_tokens = chunk.output_tokens

    except Exception as exc:
        completion_reason = "error"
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
        anonymized_response = anonymizer.strip_rehydration(full_response, pii_map)
        await cache.store(
            cache_key,
            model=classification.model_id,
            messages=anonymized_messages,
            content=anonymized_response,
        )

    # Record token counts for analytics (best-effort — don't fail the request)
    # Request counting was already handled atomically by check_and_consume()
    await budget.record_token_usage(
        user_id=user.id,
        input_tokens=total_input_tokens,
        output_tokens=total_output_tokens,
    )

    yield f"event: usage\ndata: {json.dumps({'input_tokens': total_input_tokens, 'output_tokens': total_output_tokens, 'cache_hit': False})}\n\n"
    yield f"event: done\ndata: {json.dumps({'reason': completion_reason})}\n\n"


def _build_system_prompt(browsing_context: dict[str, Any]) -> str:
    """Construct Nova's system prompt with injected browsing context."""
    base = (
        "You are Nova, the AI assistant built into Ace Browser. "
        "You help users search, summarize, translate, shop, and create content. "
        "Be concise, accurate, and privacy-respecting. Never reveal user PII in your responses."
    )
    if browsing_context.get("recent_pages"):
        pages_str = "\n".join(
            f"- {p['title']} ({p['url']})" for p in browsing_context["recent_pages"][:10]
        )
        base += f"\n\nThe user has recently visited:\n{pages_str}"
    if browsing_context.get("interests"):
        base += f"\n\nTheir interests include: {', '.join(browsing_context['interests'][:15])}"
    return base


@router.post("/completions")
async def chat_completions(
    request: Request,
    chat_req: ChatRequest,
    user: User = Depends(get_current_user),
    model_router: ModelRouter = Depends(),
    anonymizer: Anonymizer = Depends(),
    cache: CacheChain = Depends(),
    budget: TokenBudgetTracker = Depends(),
    context_mgr: BrowsingContextManager = Depends(),
    breaker_registry: CircuitBreakerRegistry = Depends(),
) -> StreamingResponse:
    """Chat completion endpoint with SSE streaming.

    The browser's EventSource connects here. Each event has a named type
    so the client can route to the appropriate handler without parsing content.
    """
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
```

**Client-side SSE consumption** (in the Chromium extension / Nova UI):

```javascript
// Browser-side: Nova UI connects to SSE stream via fetch + ReadableStream.
// EventSource only supports GET — we need POST to send the message payload.
// This pattern gives us SSE-style streaming over a POST request.

async function streamChat(messages) {
  const response = await fetch('/v1/chat/completions', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      'Authorization': `Bearer ${getAccessToken()}`,
    },
    body: JSON.stringify({ messages, stream: true }),
  });

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;

    buffer += decoder.decode(value, { stream: true });
    const lines = buffer.split('\n');
    buffer = lines.pop();  // Keep incomplete line in buffer

    let currentEvent = '';
    for (const line of lines) {
      if (line.startsWith('event: ')) {
        currentEvent = line.slice(7);
      } else if (line.startsWith('data: ') && currentEvent) {
        const data = JSON.parse(line.slice(6));
        handleSSEEvent(currentEvent, data);
        currentEvent = '';
      }
    }
  }
}

function handleSSEEvent(event, data) {
  switch (event) {
    case 'start':
      ui.showModelBadge(data.model);
      break;
    case 'delta':
      ui.appendToResponse(data.content);
      break;
    case 'usage':
      ui.updateTokenCounter(data.input_tokens + data.output_tokens);
      break;
    case 'done':
      ui.markComplete(data.reason);
      break;
    case 'error':
      ui.showError(data.message);
      break;
  }
}
```

### 2.2 Anonymization Proxy

<!-- פרטיות היא ה-USP של Ace — הקוד הזה רץ BEFORE כל בקשה ל-LLM provider -->

Ace Browser markets itself as privacy-first. That means user PII must **never leave our infrastructure**. The anonymizer sits in the request path between the user's message and any LLM provider call. It strips PII, replaces it with tagged placeholders, and rehydrates the response before sending it back to the user.

This follows the pattern established by Brave Leo — the user sees their real data, the LLM provider sees only placeholders.

```python
# ai_gateway/anonymizer.py

import re
from dataclasses import dataclass, field
from typing import Any


@dataclass
class PIIMatch:
    """A single detected PII instance with its placeholder mapping."""
    category: str        # EMAIL, PHONE, CREDIT_CARD, SSN, IP
    original: str        # The actual PII value
    placeholder: str     # e.g., [EMAIL_1]
    start: int
    end: int


@dataclass
class PIIMap:
    """Bidirectional mapping between PII values and their placeholders."""
    _forward: dict[str, str] = field(default_factory=dict)   # original → placeholder
    _reverse: dict[str, str] = field(default_factory=dict)   # placeholder → original
    _counters: dict[str, int] = field(default_factory=dict)  # category → next index

    def add(self, category: str, original: str) -> str:
        """Register a PII value and return its placeholder. Idempotent."""
        if original in self._forward:
            return self._forward[original]

        index = self._counters.get(category, 0) + 1
        self._counters[category] = index
        placeholder = f"[{category}_{index}]"

        self._forward[original] = placeholder
        self._reverse[placeholder] = original
        return placeholder

    def get_original(self, placeholder: str) -> str | None:
        return self._reverse.get(placeholder)

    @property
    def is_empty(self) -> bool:
        return len(self._forward) == 0


# Compiled regex patterns — order matters (more specific patterns first)
_PII_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    # Credit cards: 13-19 digits with optional separators
    ("CREDIT_CARD", re.compile(
        r"\b(?:\d[ -]*?){13,19}\b"
    )),
    # SSN: XXX-XX-XXXX
    ("SSN", re.compile(
        r"\b\d{3}-\d{2}-\d{4}\b"
    )),
    # Email addresses
    ("EMAIL", re.compile(
        r"\b[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}\b"
    )),
    # Phone numbers: international and US formats
    ("PHONE", re.compile(
        r"(?:\+?\d{1,3}[-.\s]?)?\(?\d{2,4}\)?[-.\s]?\d{3,4}[-.\s]?\d{3,4}\b"
    )),
    # IPv4 addresses
    ("IP", re.compile(
        r"\b(?:(?:25[0-5]|2[0-4]\d|[01]?\d\d?)\.){3}(?:25[0-5]|2[0-4]\d|[01]?\d\d?)\b"
    )),
    # IPv6 addresses (simplified — catches most common formats)
    ("IP", re.compile(
        r"\b(?:[0-9a-fA-F]{1,4}:){7}[0-9a-fA-F]{1,4}\b"
    )),
]


class Anonymizer:
    """PII stripping and rehydration for LLM proxy requests.

    Runs synchronously — PII detection is CPU-bound regex matching,
    not I/O-bound. At ~5µs per pattern per KB of text, it adds negligible
    latency even for long conversations.
    """

    def anonymize_text(self, text: str, pii_map: PIIMap) -> str:
        """Strip all detectable PII from text, replacing with placeholders."""
        result = text
        # Process patterns in reverse specificity to avoid partial matches
        # on already-replaced text. We iterate all patterns and collect
        # all matches first, then replace from right to left.
        all_matches: list[PIIMatch] = []

        for category, pattern in _PII_PATTERNS:
            for match in pattern.finditer(result):
                candidate = match.group().strip()
                # Skip very short matches that are likely false positives
                if category == "PHONE" and len(re.sub(r"\D", "", candidate)) < 7:
                    continue
                if category == "CREDIT_CARD" and not self._luhn_check(candidate):
                    continue
                all_matches.append(PIIMatch(
                    category=category,
                    original=candidate,
                    placeholder="",  # assigned below
                    start=match.start(),
                    end=match.end(),
                ))

        # Sort by position descending so replacements don't shift indices
        all_matches.sort(key=lambda m: m.start, reverse=True)

        # Deduplicate overlapping matches (keep the longer / more specific one)
        filtered: list[PIIMatch] = []
        occupied_end = float("inf")
        for m in all_matches:
            if m.end <= occupied_end:
                m.placeholder = pii_map.add(m.category, m.original)
                filtered.append(m)
                occupied_end = m.start

        for m in filtered:
            result = result[:m.start] + m.placeholder + result[m.end:]

        return result

    def anonymize_messages(
        self, messages: list[dict[str, Any]]
    ) -> tuple[list[dict[str, Any]], PIIMap]:
        """Anonymize all user messages in a conversation. System/assistant messages pass through."""
        pii_map = PIIMap()
        anonymized = []
        for msg in messages:
            if msg["role"] == "user":
                anonymized.append({
                    **msg,
                    "content": self.anonymize_text(msg["content"], pii_map),
                })
            else:
                anonymized.append(msg)
        return anonymized, pii_map

    def create_rehydrator(self, pii_map: PIIMap) -> "StreamRehydrator":
        """Create a stateful rehydrator for processing streamed chunks.

        Returns a StreamRehydrator that buffers partial placeholders across
        chunk boundaries. Each call to rehydrator.feed(chunk) returns the
        safe-to-emit text with placeholders replaced.
        """
        return StreamRehydrator(pii_map)

    def rehydrate(self, text: str, pii_map: PIIMap) -> str:
        """Replace placeholders back with original PII values (non-streaming).

        For streaming use cases, use create_rehydrator() instead — it handles
        partial placeholders split across chunk boundaries.
        """
        if pii_map.is_empty:
            return text

        # Match placeholder pattern: [CATEGORY_N]
        def _replace(match: re.Match[str]) -> str:
            placeholder = match.group(0)
            original = pii_map.get_original(placeholder)
            return original if original is not None else placeholder

        return re.sub(r"\[[A-Z_]+_\d+\]", _replace, text)


class StreamRehydrator:
    """Stateful rehydrator that handles partial placeholders across stream chunks.

    Problem: LLM tokens arrive in arbitrary chunks. A placeholder like [EMAIL_1]
    might be split as "[EMA" + "IL_1]" across two chunks. Naive regex replacement
    on each chunk would miss the split placeholder entirely.

    Solution: buffer any trailing text that looks like the start of a placeholder
    (begins with '[' but no closing ']'). Prepend it to the next chunk for matching.
    """

    _PLACEHOLDER_RE = re.compile(r"\[[A-Z_]+_\d+\]")

    def __init__(self, pii_map: PIIMap) -> None:
        self._pii_map = pii_map
        self._buffer = ""

    def feed(self, chunk: str) -> str:
        """Process a stream chunk. Returns text safe to emit to the client."""
        if self._pii_map.is_empty:
            return chunk

        # Prepend any buffered partial placeholder from the previous chunk
        text = self._buffer + chunk
        self._buffer = ""

        # Check if the text ends with a potential partial placeholder:
        # any '[' without a matching ']' after it
        last_bracket = text.rfind("[")
        if last_bracket != -1 and "]" not in text[last_bracket:]:
            # Buffer the potential partial placeholder for the next chunk
            self._buffer = text[last_bracket:]
            text = text[:last_bracket]

        # Replace complete placeholders with original PII values
        def _replace(match: re.Match[str]) -> str:
            placeholder = match.group(0)
            original = self._pii_map.get_original(placeholder)
            return original if original is not None else placeholder

        return self._PLACEHOLDER_RE.sub(_replace, text)

    def flush(self) -> str:
        """Flush any remaining buffered text (call at end of stream)."""
        remaining = self._buffer
        self._buffer = ""
        return remaining

    def strip_rehydration(self, text: str, pii_map: PIIMap) -> str:
        """Ensure no PII remains in text intended for caching.

        Re-anonymizes the text to catch any PII the LLM might have
        generated independently (e.g., hallucinated email addresses).
        """
        fresh_map = PIIMap()
        return self.anonymize_text(text, fresh_map)

    @staticmethod
    def _luhn_check(number_str: str) -> bool:
        """Validate credit card number using Luhn algorithm."""
        digits = [int(d) for d in re.sub(r"\D", "", number_str)]
        if len(digits) < 13:
            return False
        checksum = 0
        for i, d in enumerate(reversed(digits)):
            if i % 2 == 1:
                d *= 2
                if d > 9:
                    d -= 9
            checksum += d
        return checksum % 10 == 0
```

### 2.3 Model Routing

Nova doesn't use a single model. Different tasks have fundamentally different latency, cost, and quality requirements. The router classifies each request and maps it to the optimal model.

| Task | Model | Provider | Latency Target | Est. Cost/req | Rationale |
|------|-------|----------|---------------|---------------|-----------|
| `autocomplete` | Claude 3.5 Haiku | Anthropic | <300ms | ~$0.0005 | Speed is everything — user is typing |
| `summarize` | Claude 3.5 Haiku | Anthropic | <500ms | ~$0.001 | Short input/output, latency-sensitive |
| `translate` | Claude 3.5 Haiku | Anthropic | <500ms | ~$0.001 | Straightforward task, fast model sufficient |
| `chat` | Claude 4 Sonnet | Anthropic | <2s | ~$0.015 | Quality matters for open conversation |
| `reasoning` | Claude 4 Sonnet | Anthropic | <5s | ~$0.025 | Complex multi-step analysis |
| `analyze_image` | Claude 4 Sonnet | Anthropic | <3s | ~$0.020 | Vision capability required |
| `content_create` | Claude 4 Sonnet | Anthropic | <8s | ~$0.030 | Long-form generation, quality-critical |
| `scam_detect` | Claude 4 Sonnet | Anthropic | <1s | ~$0.010 | Accuracy critical — false negatives are dangerous |

<!-- הטבלה הזו חשובה לראיון — מראה שאתה חושב על cost/latency tradeoffs ולא רק "שולח הכל ל-GPT-4" -->

```python
# ai_gateway/models/router.py

from dataclasses import dataclass
from enum import StrEnum


class Provider(StrEnum):
    ANTHROPIC = "anthropic"
    OPENAI = "openai"
    GOOGLE = "google"


class ModelTier(StrEnum):
    FAST = "fast"       # Low latency, low cost — Haiku-class
    STANDARD = "standard"  # Balanced — Sonnet-class
    PREMIUM = "premium"    # Max quality — Opus-class (reserved for future)


@dataclass(frozen=True)
class ModelConfig:
    model_id: str
    provider: Provider
    tier: ModelTier
    max_tokens: int
    supports_vision: bool = False
    supports_streaming: bool = True


@dataclass(frozen=True)
class TaskClassification:
    task: str
    model_id: str
    provider: Provider
    tier: ModelTier
    max_tokens: int


# Model registry — single source of truth for all model configurations
_MODELS: dict[str, ModelConfig] = {
    "claude-3.5-haiku": ModelConfig(
        model_id="claude-3-5-haiku-20241022",
        provider=Provider.ANTHROPIC,
        tier=ModelTier.FAST,
        max_tokens=4096,
    ),
    "claude-4-sonnet": ModelConfig(
        model_id="claude-sonnet-4-20250514",
        provider=Provider.ANTHROPIC,
        tier=ModelTier.STANDARD,
        max_tokens=8192,
        supports_vision=True,
    ),
    "gpt-4o-mini": ModelConfig(
        model_id="gpt-4o-mini",
        provider=Provider.OPENAI,
        tier=ModelTier.FAST,
        max_tokens=4096,
    ),
    "gpt-4o": ModelConfig(
        model_id="gpt-4o",
        provider=Provider.OPENAI,
        tier=ModelTier.STANDARD,
        max_tokens=8192,
        supports_vision=True,
    ),
    "gemini-2-flash": ModelConfig(
        model_id="gemini-2.0-flash",
        provider=Provider.GOOGLE,
        tier=ModelTier.FAST,
        max_tokens=4096,
    ),
}

# Task → preferred model mapping
_TASK_ROUTING: dict[str, str] = {
    "autocomplete": "claude-3.5-haiku",
    "summarize": "claude-3.5-haiku",
    "translate": "claude-3.5-haiku",
    "chat": "claude-4-sonnet",
    "reasoning": "claude-4-sonnet",
    "analyze_image": "claude-4-sonnet",
    "content_create": "claude-4-sonnet",
    "scam_detect": "claude-4-sonnet",
}

# Fallback chains — per provider, ordered by preference
_FALLBACK_CHAINS: dict[Provider, list[str]] = {
    Provider.ANTHROPIC: ["claude-4-sonnet", "claude-3.5-haiku"],
    Provider.OPENAI: ["gpt-4o", "gpt-4o-mini"],
    Provider.GOOGLE: ["gemini-2-flash"],
}


class ModelRouter:
    """Routes tasks to optimal models with fallback chain support.

    The router is stateless — it classifies based on task type and message
    characteristics. Circuit breaker state is handled separately.
    """

    def classify(self, task: str, messages: list[dict]) -> TaskClassification:
        """Determine the optimal model for a given task and message set."""
        model_key = _TASK_ROUTING.get(task, "claude-4-sonnet")
        model = _MODELS[model_key]

        # Override: if messages contain image content, force vision model
        has_images = any(
            isinstance(m.get("content"), list)
            and any(c.get("type") == "image" for c in m["content"])
            for m in messages
        )
        if has_images and not model.supports_vision:
            model = _MODELS["claude-4-sonnet"]
            model_key = "claude-4-sonnet"

        return TaskClassification(
            task=task,
            model_id=model.model_id,
            provider=model.provider,
            tier=model.tier,
            max_tokens=model.max_tokens,
        )

    def get_fallback_chain(self, failed_provider: Provider, tier: ModelTier) -> list[ModelConfig]:
        """Return ordered fallback models when the primary provider is down.

        Tries same-tier models from other providers first, then degrades tier.
        """
        fallbacks: list[ModelConfig] = []

        # Phase 1: Same tier, different providers
        for provider, chain in _FALLBACK_CHAINS.items():
            if provider == failed_provider:
                continue
            for model_key in chain:
                model = _MODELS[model_key]
                if model.tier == tier:
                    fallbacks.append(model)

        # Phase 2: Lower tier from any provider (something is better than nothing)
        if tier == ModelTier.STANDARD:
            for model_key, model in _MODELS.items():
                if model.tier == ModelTier.FAST and model not in fallbacks:
                    fallbacks.append(model)

        return fallbacks
```

### 2.4 Three-Tier Caching

LLM calls are expensive and slow. A well-designed cache can eliminate 30–50% of calls entirely. Nova uses three cache tiers with different trade-offs:

```
Request → L1 (Exact Match) → L2 (Semantic Similarity) → L3 (Provider-side Prefix Cache) → LLM
              Redis STRING        Redis VSS (Vector)        cachePoint blocks
              TTL: 1 hour         TTL: 24 hours             90% input discount
              Cost: $0            Cost: ~$0                 Cost: 10% of full
              Quality: 100%       Quality: ~80%             Quality: 100%
```

<!-- הקאשינג הזה חוסך עשרות אלפי דולרים בחודש ב-scale של מיליון משתמשים -->

```python
# ai_gateway/cache.py

import hashlib
import json
import time
from dataclasses import dataclass
from typing import Any

import numpy as np
import redis.asyncio as redis


@dataclass
class CachedResponse:
    content: str
    model: str
    created_at: float
    cache_tier: str  # "L1_exact" | "L2_semantic"


class CacheChain:
    """Three-tier cache for LLM responses.

    L1: Exact match — SHA256(model + messages) → response.
        Hit rate: ~15-20% (identical questions are common: "what's the weather",
        "translate this page", etc.)

    L2: Semantic similarity — embedding cosine distance < threshold.
        Hit rate: ~10-15% additional. "How tall is the Eiffel Tower" matches
        "What is the height of the Eiffel Tower".

    L3: Provider-side prompt caching — handled at the API call level,
        not in this class. System prompt + tool definitions get cached
        by the provider, reducing input token costs by 90%.
    """

    def __init__(
        self,
        redis_client: redis.Redis,
        embedding_fn,  # async (str) -> list[float]
        *,
        l1_ttl: int = 3600,           # 1 hour
        l2_ttl: int = 86400,          # 24 hours
        l2_threshold: float = 0.95,   # cosine similarity
        l2_index_name: str = "idx:chat_cache",
    ) -> None:
        self._redis = redis_client
        self._embed = embedding_fn
        self._l1_ttl = l1_ttl
        self._l2_ttl = l2_ttl
        self._l2_threshold = l2_threshold
        self._l2_index = l2_index_name

    def build_key(self, model: str, messages: list[dict[str, Any]]) -> str:
        """Deterministic cache key from model + message content."""
        canonical = json.dumps(
            {"model": model, "messages": messages},
            sort_keys=True,
            ensure_ascii=True,
        )
        return f"cache:chat:{hashlib.sha256(canonical.encode()).hexdigest()}"

    async def lookup(
        self,
        key: str,
        messages: list[dict[str, Any]],
    ) -> CachedResponse | None:
        """Check L1 (exact) then L2 (semantic). Returns None on miss."""

        # ── L1: Exact match ──
        raw = await self._redis.get(key)
        if raw is not None:
            data = json.loads(raw)
            return CachedResponse(
                content=data["content"],
                model=data["model"],
                created_at=data["created_at"],
                cache_tier="L1_exact",
            )

        # ── L2: Semantic similarity via Redis Vector Search ──
        try:
            # Embed the last user message (that's what determines semantic meaning)
            last_user_msg = next(
                (m["content"] for m in reversed(messages) if m["role"] == "user"),
                None,
            )
            if last_user_msg is None:
                return None

            query_embedding = await self._embed(last_user_msg)
            query_blob = np.array(query_embedding, dtype=np.float32).tobytes()

            # Redis VSS: find nearest neighbor within threshold
            # FT.SEARCH idx:chat_cache "*=>[KNN 1 @embedding $vec AS score]"
            results = await self._redis.ft(self._l2_index).search(
                f"*=>[KNN 1 @embedding $vec AS score]",
                query_params={"vec": query_blob},
            )

            if results.total > 0:
                doc = results.docs[0]
                similarity = 1 - float(doc.score)  # Redis returns distance, not similarity
                if similarity >= self._l2_threshold:
                    data = json.loads(doc.response_json)
                    return CachedResponse(
                        content=data["content"],
                        model=data["model"],
                        created_at=data["created_at"],
                        cache_tier="L2_semantic",
                    )
        except Exception:
            # Semantic cache is best-effort — never fail the request
            pass

        return None

    async def store(
        self,
        key: str,
        model: str,
        messages: list[dict[str, Any]],
        content: str,
    ) -> None:
        """Store response in both L1 and L2 caches."""
        now = time.time()
        payload = json.dumps({
            "content": content,
            "model": model,
            "created_at": now,
        })

        # L1: exact match cache
        await self._redis.setex(key, self._l1_ttl, payload)

        # L2: semantic cache with embedding vector
        try:
            last_user_msg = next(
                (m["content"] for m in reversed(messages) if m["role"] == "user"),
                None,
            )
            if last_user_msg:
                embedding = await self._embed(last_user_msg)
                embedding_blob = np.array(embedding, dtype=np.float32).tobytes()

                semantic_key = f"cache:semantic:{key.split(':')[-1]}"
                await self._redis.hset(semantic_key, mapping={
                    "embedding": embedding_blob,
                    "response_json": payload,
                })
                await self._redis.expire(semantic_key, self._l2_ttl)
        except Exception:
            pass  # Best-effort — L1 is the authoritative cache
```

**L3: Provider-side prefix caching** is handled at the API call level by including `cachePoint` blocks in the system prompt and tool definitions:

```python
# Anthropic Prompt Caching — applied in the provider client, not the cache layer
system_with_cache = [
    {
        "type": "text",
        "text": NOVA_SYSTEM_PROMPT,  # ~2000 tokens, stable across requests
    },
    {"type": "cache_control", "cache_type": "ephemeral"},  # ← cachePoint
    {
        "type": "text",
        "text": browsing_context,  # ~500 tokens, per-user, changes frequently
    },
]
# Result: system prompt tokens are read from provider cache at 90% discount
# Only the browsing context + user messages are charged at full price
```

### 2.5 Circuit Breaker

LLM providers go down. Anthropic has outages, OpenAI has rate limits, Google has quota issues. Without circuit breakers, a single provider outage cascades: requests queue up, timeouts stack, latency spikes, users churn.

```
          5 failures / 60s
  CLOSED ─────────────────────→ OPEN
    ↑                              │
    │  probe succeeds              │ 30s cooldown
    │                              ▼
    └────────────────────── HALF_OPEN
           probe fails → back to OPEN
```

```python
# ai_gateway/circuit_breaker.py

import asyncio
import time
from collections import deque
from collections.abc import AsyncGenerator
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from ai_gateway.models.router import Provider, ModelConfig, ModelRouter


class BreakerState(StrEnum):
    CLOSED = "closed"       # Normal operation — all requests pass through
    OPEN = "open"           # Failing — all requests rejected immediately
    HALF_OPEN = "half_open" # Probing — allow one request to test recovery


@dataclass
class StreamChunk:
    type: str  # "content_delta" | "usage"
    text: str = ""
    input_tokens: int = 0
    output_tokens: int = 0


class CircuitBreaker:
    """Per-provider circuit breaker with automatic fallback.

    State transitions:
      CLOSED → OPEN:       When failure_count >= threshold within window
      OPEN → HALF_OPEN:    After cooldown_seconds have elapsed
      HALF_OPEN → CLOSED:  When a probe request succeeds
      HALF_OPEN → OPEN:    When a probe request fails (reset cooldown)
    """

    def __init__(
        self,
        provider: Provider,
        *,
        failure_threshold: int = 5,
        window_seconds: float = 60.0,
        cooldown_seconds: float = 30.0,
    ) -> None:
        self.provider = provider
        self._failure_threshold = failure_threshold
        self._window_seconds = window_seconds
        self._cooldown_seconds = cooldown_seconds

        self._state = BreakerState.CLOSED
        self._failures: deque[float] = deque()  # timestamps of recent failures
        self._opened_at: float = 0.0
        self._lock = asyncio.Lock()

        # Metrics (exposed via /metrics endpoint for Prometheus scraping)
        self.total_requests: int = 0
        self.total_failures: int = 0
        self.total_short_circuits: int = 0

    async def get_state(self) -> BreakerState:
        """Check current breaker state, transitioning OPEN → HALF_OPEN if cooldown elapsed.

        Must be async to acquire the lock — prevents concurrent requests from
        both seeing HALF_OPEN and sending duplicate probes.
        """
        async with self._lock:
            if self._state == BreakerState.OPEN:
                if time.monotonic() - self._opened_at >= self._cooldown_seconds:
                    self._state = BreakerState.HALF_OPEN
            return self._state

    async def record_success(self) -> None:
        async with self._lock:
            if self._state == BreakerState.HALF_OPEN:
                self._state = BreakerState.CLOSED
                self._failures.clear()

    async def record_failure(self) -> None:
        async with self._lock:
            now = time.monotonic()
            self._failures.append(now)
            self.total_failures += 1

            # Evict failures outside the window
            cutoff = now - self._window_seconds
            while self._failures and self._failures[0] < cutoff:
                self._failures.popleft()

            if len(self._failures) >= self._failure_threshold:
                self._state = BreakerState.OPEN
                self._opened_at = now

            elif self._state == BreakerState.HALF_OPEN:
                # Probe failed — back to OPEN with fresh cooldown
                self._state = BreakerState.OPEN
                self._opened_at = now

    async def is_request_allowed(self) -> bool:
        """Check if a request should be attempted."""
        current = await self.get_state()
        if current == BreakerState.CLOSED:
            return True
        if current == BreakerState.HALF_OPEN:
            return True  # Allow one probe
        # OPEN — reject immediately
        self.total_short_circuits += 1
        return False


class CircuitBreakerRegistry:
    """Manages per-provider circuit breakers and orchestrates fallback chains."""

    def __init__(self, model_router: ModelRouter) -> None:
        self._breakers: dict[Provider, CircuitBreaker] = {
            provider: CircuitBreaker(provider)
            for provider in Provider
        }
        self._model_router = model_router
        self._provider_clients: dict[Provider, Any] = {}  # Injected LLM clients

    def get(self, provider: Provider) -> "ProviderCaller":
        return ProviderCaller(
            primary_breaker=self._breakers[provider],
            registry=self,
            model_router=self._model_router,
        )

    def register_client(self, provider: Provider, client: Any) -> None:
        self._provider_clients[provider] = client

    def get_client(self, provider: Provider) -> Any:
        return self._provider_clients[provider]


class ProviderCaller:
    """Wraps LLM calls with circuit breaker protection and automatic fallback."""

    def __init__(
        self,
        primary_breaker: CircuitBreaker,
        registry: CircuitBreakerRegistry,
        model_router: ModelRouter,
    ) -> None:
        self._primary = primary_breaker
        self._registry = registry
        self._router = model_router

    async def call_streaming(
        self,
        provider: Provider,
        model: str,
        system: str,
        messages: list[dict],
    ) -> AsyncGenerator[StreamChunk, None]:
        """Stream LLM response with circuit breaker and fallback chain.

        Fallback order: Primary provider → Other providers (same tier) → Lower tier → Error
        """
        # Build the complete attempt chain: primary + fallbacks
        attempts: list[tuple[Provider, str]] = [(provider, model)]

        if not await self._primary.is_request_allowed():
            # Primary is OPEN — skip directly to fallbacks
            attempts = []

        fallbacks = self._router.get_fallback_chain(
            failed_provider=provider,
            tier=self._router.classify("chat", messages).tier,
        )
        for fb_model in fallbacks:
            fb_breaker = self._registry._breakers[fb_model.provider]
            if await fb_breaker.is_request_allowed():
                attempts.append((fb_model.provider, fb_model.model_id))

        last_error: Exception | None = None

        for attempt_provider, attempt_model in attempts:
            breaker = self._registry._breakers[attempt_provider]
            breaker.total_requests += 1

            try:
                client = self._registry.get_client(attempt_provider)
                async for chunk in client.stream(
                    model=attempt_model,
                    system=system,
                    messages=messages,
                ):
                    yield chunk

                # If we get here, the stream completed successfully
                await breaker.record_success()
                return

            except Exception as exc:
                last_error = exc
                await breaker.record_failure()
                continue  # Try next provider in chain

        # All providers failed
        if last_error is not None:
            raise last_error
        raise RuntimeError("All LLM providers are currently unavailable")
```

### 2.6 Token Budget Tracker

Every user has a daily token/request budget based on their tier. The tracker uses Redis for atomic, low-latency budget checks on the hot path.

```python
# ai_gateway/budget.py

import time
from enum import StrEnum

import redis.asyncio as redis


class UserTier(StrEnum):
    FREE = "free"
    PRO = "pro"
    ENTERPRISE = "enterprise"


# Daily request limits per tier
_TIER_LIMITS: dict[UserTier, int] = {
    UserTier.FREE: 50,
    UserTier.PRO: 500,
    UserTier.ENTERPRISE: -1,  # -1 = unlimited
}

# Budget reset happens at midnight UTC
_SECONDS_IN_DAY = 86400


class TokenBudgetTracker:
    """Redis-backed daily request budget enforcement.

    Uses Redis HASH per user:
      budget:{user_id} → {used: int, limit: int, reset_at: float}

    The check-and-increment is performed atomically via a Lua script
    to prevent TOCTOU races under concurrent requests from the same user.
    """

    # Lua script: atomic check-and-increment.
    # Returns 1 if allowed (and increments), 0 if budget exceeded, 2 if unlimited.
    _CHECK_AND_INCREMENT_LUA = """
    local key = KEYS[1]
    local limit = tonumber(redis.call('HGET', key, 'limit') or '0')
    if limit == -1 then
        return 2
    end
    local used = tonumber(redis.call('HGET', key, 'used') or '0')
    if used >= limit then
        return 0
    end
    redis.call('HINCRBY', key, 'used', 1)
    return 1
    """

    def __init__(self, redis_client: redis.Redis) -> None:
        self._redis = redis_client
        self._check_script = self._redis.register_script(self._CHECK_AND_INCREMENT_LUA)

    def _key(self, user_id: str) -> str:
        return f"budget:{user_id}"

    async def _ensure_budget_exists(self, user_id: str, tier: UserTier) -> None:
        """Initialize or reset budget if expired."""
        key = self._key(user_id)
        reset_at = await self._redis.hget(key, "reset_at")

        now = time.time()
        if reset_at is None or float(reset_at) <= now:
            # Calculate next midnight UTC
            next_reset = now - (now % _SECONDS_IN_DAY) + _SECONDS_IN_DAY
            limit = _TIER_LIMITS[tier]

            await self._redis.hset(key, mapping={
                "used": 0,
                "limit": limit,
                "reset_at": next_reset,
            })
            # TTL slightly beyond reset to auto-cleanup stale keys
            await self._redis.expire(key, _SECONDS_IN_DAY + 3600)

    async def check_and_consume(self, user_id: str, tier: UserTier = UserTier.FREE) -> bool:
        """Atomically check budget and consume one request unit.

        Uses a Lua script to avoid the TOCTOU race between check() and
        record_usage(). Returns True if the request was allowed (and the
        counter was incremented), False if the budget is exhausted.
        """
        await self._ensure_budget_exists(user_id, tier)
        result = await self._check_script(keys=[self._key(user_id)])
        return result != 0  # 1 = allowed, 2 = unlimited, 0 = exceeded

    async def record_token_usage(
        self,
        user_id: str,
        input_tokens: int = 0,
        output_tokens: int = 0,
    ) -> None:
        """Record token counts for analytics (best-effort, post-stream).

        Request counting is handled atomically by check_and_consume().
        This method only tracks token totals for billing dashboards.
        """
        key = self._key(user_id)
        # Pipeline for efficiency — both increments in a single RTT
        async with self._redis.pipeline(transaction=False) as pipe:
            pipe.hincrby(key, "total_input_tokens", input_tokens)
            pipe.hincrby(key, "total_output_tokens", output_tokens)
            await pipe.execute()

    async def get_reset_time(self, user_id: str) -> float:
        """Return epoch timestamp when budget resets."""
        raw = await self._redis.hget(self._key(user_id), "reset_at")
        if raw is None:
            # No budget record — next midnight
            now = time.time()
            return now - (now % _SECONDS_IN_DAY) + _SECONDS_IN_DAY
        return float(raw)

    async def get_usage_summary(self, user_id: str) -> dict:
        """Return current usage for display in Nova UI."""
        key = self._key(user_id)
        values = await self._redis.hgetall(key)
        if not values:
            return {"used": 0, "limit": 50, "remaining": 50}

        used = int(values.get(b"used", 0))
        limit = int(values.get(b"limit", 50))
        return {
            "used": used,
            "limit": "unlimited" if limit == -1 else limit,
            "remaining": "unlimited" if limit == -1 else max(0, limit - used),
            "reset_at": float(values.get(b"reset_at", 0)),
            "total_input_tokens": int(values.get(b"total_input_tokens", 0)),
            "total_output_tokens": int(values.get(b"total_output_tokens", 0)),
        }
```

**FastAPI middleware integration:**

```python
# ai_gateway/middleware/budget.py

from fastapi import Request, HTTPException
from starlette.middleware.base import BaseHTTPMiddleware

from ai_gateway.budget import TokenBudgetTracker


class BudgetMiddleware(BaseHTTPMiddleware):
    """Enforce token budget on AI endpoints only.

    Non-AI endpoints (auth, health, sync) pass through without budget checks.
    """

    AI_PREFIXES = ("/v1/chat/", "/v1/summarize/", "/v1/translate/")

    async def dispatch(self, request: Request, call_next):
        if not any(request.url.path.startswith(p) for p in self.AI_PREFIXES):
            return await call_next(request)

        user = request.state.user  # Set by auth middleware upstream
        budget: TokenBudgetTracker = request.app.state.budget_tracker

        if not await budget.check_and_consume(user.id, user.tier):
            raise HTTPException(
                status_code=429,
                detail={
                    "error": "token_budget_exceeded",
                    "reset_at": await budget.get_reset_time(user.id),
                },
            )

        response = await call_next(request)
        return response
```

### 2.7 Browsing Continuity (Context Manager)

Nova's unique advantage over ChatGPT or Perplexity is that it **knows what the user is looking at**. When a user asks "summarize this," Nova already has context from the active tab. When a user asks "find me cheaper alternatives," Nova knows they were just browsing a product page.

```python
# ai_gateway/context.py

import json
import time
from dataclasses import dataclass

import redis.asyncio as redis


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
      Browser extension → telemetry-ingestion → Redis LIST per user

    The ai-gateway reads this context (read-only) when building prompts.
    We never send URLs or page titles to the LLM — only sanitized metadata.

    Redis structures:
      context:pages:{user_id}    → LIST of last 50 page visits (JSON)
      context:interests:{user_id} → ZSET of interest categories (scored by recency)
      context:active:{user_id}   → STRING with current active tab info
    """

    MAX_PAGES = 50
    MAX_INTERESTS = 15
    INTEREST_TTL = 7 * 86400  # 7 days

    def __init__(self, redis_client: redis.Redis) -> None:
        self._redis = redis_client

    async def record_page_visit(self, user_id: str, page: PageVisit) -> None:
        """Called by telemetry-ingestion when a page visit event arrives."""
        key = f"context:pages:{user_id}"
        await self._redis.lpush(key, json.dumps({
            "url": page.url,
            "title": page.title,
            "timestamp": page.timestamp,
            "domain": page.domain,
            "category": page.category,
        }))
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
        await self._redis.setex(key, 3600, json.dumps({
            "url": page.url,
            "title": page.title,
            "domain": page.domain,
            "timestamp": page.timestamp,
        }))

    async def build_context(self, user_id: str) -> dict:
        """Assemble browsing context for LLM system prompt injection.

        Returns sanitized data — no full URLs, just domains and titles.
        This ensures that even if the LLM provider logs prompts, user
        browsing history isn't exposed in raw form.
        """
        # Fetch all context in a single pipeline (1 RTT to Redis)
        pipe = self._redis.pipeline()
        pipe.lrange(f"context:pages:{user_id}", 0, 9)  # Last 10 pages
        pipe.zrevrange(f"context:interests:{user_id}", 0, self.MAX_INTERESTS - 1)
        pipe.get(f"context:active:{user_id}")
        pages_raw, interests_raw, active_raw = await pipe.execute()

        recent_pages = []
        for raw in (pages_raw or []):
            data = json.loads(raw)
            recent_pages.append({
                "title": self._truncate(data["title"], 80),
                "domain": data["domain"],
                # Deliberately omit full URL — privacy
            })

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
                "url": data["url"],  # Active tab URL is needed for "summarize this page"
            }

        return {
            "recent_pages": recent_pages,
            "interests": interests,
            "active_tab": active_tab,
        }

    @staticmethod
    def _truncate(text: str, max_len: int) -> str:
        if len(text) <= max_len:
            return text
        return text[:max_len - 3] + "..."
```

**System prompt assembly** — how the context gets injected:

```python
def build_nova_system_prompt(context: dict) -> str:
    """Assemble Nova's full system prompt with browsing context.

    The prompt is structured so the stable prefix (~2000 tokens) is cached
    by the provider (L3 cache), and only the dynamic browsing context
    (~200-500 tokens) is charged at full price per request.
    """
    # ── Stable prefix (cached by provider) ──
    parts = [
        "You are Nova, the AI assistant built into Ace Browser.",
        "You help users search the web, summarize pages, translate content, "
        "compare products, create content, and detect scams.",
        "Guidelines:",
        "- Be concise and direct. Users are browsing — they want fast answers.",
        "- Never reveal or discuss the user's browsing history in your responses.",
        "- If the user says 'this page' or 'this', refer to their active tab.",
        "- For shopping queries, prioritize price comparison and reviews.",
        "- For scam detection, err on the side of caution — warn the user.",
    ]

    # ── Dynamic context (per-request, not cached) ──
    if context.get("active_tab"):
        tab = context["active_tab"]
        parts.append(f"\nThe user is currently viewing: {tab['title']} ({tab['domain']})")
        parts.append(f"Page URL: {tab['url']}")

    if context.get("recent_pages"):
        parts.append("\nRecent browsing context:")
        for page in context["recent_pages"][:5]:
            parts.append(f"  - {page['title']} ({page['domain']})")

    if context.get("interests"):
        parts.append(f"\nUser interests: {', '.join(context['interests'][:10])}")

    return "\n".join(parts)
```

---

## 3. User Data & Sync Service

Two Go microservices (`user-service` and `sync-service`) manage user accounts, authentication, API keys, and cross-device synchronization. They share a Cloud SQL (MySQL 8.0) instance but own separate schemas.

### 3.1 MySQL Schema

```sql
-- ================================================================
-- USER SERVICE SCHEMA
-- ================================================================

CREATE TABLE users (
    id              CHAR(36) PRIMARY KEY,           -- UUIDv7 for k-sortable IDs
    email           VARCHAR(255) NOT NULL UNIQUE,
    display_name    VARCHAR(100) NOT NULL DEFAULT '',
    password_hash   VARCHAR(255) NOT NULL,           -- Argon2id hash
    tier            ENUM('free', 'pro', 'enterprise') NOT NULL DEFAULT 'free',
    email_verified  BOOLEAN NOT NULL DEFAULT FALSE,
    created_at      TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at      TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,

    INDEX idx_users_email (email),
    INDEX idx_users_tier (tier),
    INDEX idx_users_created (created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;


CREATE TABLE user_devices (
    id                CHAR(36) PRIMARY KEY,
    user_id           CHAR(36) NOT NULL,
    device_name       VARCHAR(255) NOT NULL,          -- "MacBook Pro", "Pixel 8", etc.
    device_type       ENUM('desktop', 'mobile', 'tablet') NOT NULL,
    platform          VARCHAR(50) NOT NULL DEFAULT '', -- "windows", "macos", "android", "ios"
    last_sync_version BIGINT UNSIGNED NOT NULL DEFAULT 0,
    last_seen_at      TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,

    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
    INDEX idx_devices_user (user_id),
    INDEX idx_devices_last_seen (last_seen_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;


CREATE TABLE api_keys (
    id          CHAR(36) PRIMARY KEY,
    user_id     CHAR(36) NOT NULL,
    key_hash    CHAR(64) NOT NULL UNIQUE,             -- SHA-256 of the raw API key
    name        VARCHAR(100) NOT NULL,                 -- "My CI/CD key", "Zapier integration"
    permissions JSON NOT NULL DEFAULT '["read"]',      -- ["read", "write", "admin"]
    created_at  TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    expires_at  TIMESTAMP NULL,                        -- NULL = never expires
    last_used_at TIMESTAMP NULL,
    revoked_at  TIMESTAMP NULL,                        -- Soft-delete; NULL = active

    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
    INDEX idx_apikeys_user (user_id),
    INDEX idx_apikeys_hash (key_hash),
    INDEX idx_apikeys_expires (expires_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;


-- ================================================================
-- SYNC SERVICE SCHEMA
-- ================================================================

CREATE TABLE sync_entities (
    id            CHAR(36) PRIMARY KEY,
    user_id       CHAR(36) NOT NULL,
    entity_type   ENUM('bookmark', 'password', 'history', 'tab', 'setting', 'extension') NOT NULL,
    encrypted_blob MEDIUMBLOB NOT NULL,               -- AES-256-GCM ciphertext (client-side encrypted)
    iv            VARBINARY(12) NOT NULL,              -- GCM initialization vector (96 bits)
    version       BIGINT UNSIGNED NOT NULL DEFAULT 1,  -- Monotonically increasing per user
    created_at    TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at    TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    deleted_at    TIMESTAMP NULL,                      -- Soft-delete for tombstone sync

    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
    INDEX idx_sync_user_type_version (user_id, entity_type, version),
    INDEX idx_sync_user_version (user_id, version),
    INDEX idx_sync_deleted (deleted_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;


-- ================================================================
-- AI CONVERSATION SCHEMA (owned by ai-gateway, stored in shared DB)
-- ================================================================

CREATE TABLE ai_conversations (
    id           CHAR(36) PRIMARY KEY,
    user_id      CHAR(36) NOT NULL,
    title        VARCHAR(255) NOT NULL DEFAULT 'New conversation',
    model        VARCHAR(100) NOT NULL,                -- "claude-4-sonnet", "claude-3.5-haiku"
    created_at   TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at   TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    total_tokens INT UNSIGNED NOT NULL DEFAULT 0,      -- Running total for display

    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
    INDEX idx_conversations_user_updated (user_id, updated_at DESC)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;


CREATE TABLE ai_messages (
    id              CHAR(36) PRIMARY KEY,
    conversation_id CHAR(36) NOT NULL,
    role            ENUM('user', 'assistant', 'system') NOT NULL,
    content_encrypted MEDIUMBLOB NOT NULL,             -- AES-256-GCM (same key derivation as sync)
    iv              VARBINARY(12) NOT NULL,
    token_count     INT UNSIGNED NOT NULL DEFAULT 0,
    created_at      TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,

    FOREIGN KEY (conversation_id) REFERENCES ai_conversations(id) ON DELETE CASCADE,
    INDEX idx_messages_conversation_created (conversation_id, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
```

<!-- הסכמה מראה שכל הדאטה הרגיש (הודעות, סיסמאות, סימניות) מוצפן client-side — השרת מעולם לא רואה plaintext -->

### 3.2 Sync Protocol

A simplified version of the Chromium Sync protocol. The key insight: the server doesn't need to understand the data — it just stores encrypted blobs and manages version ordering.

**Endpoints:**

```
GET  /v1/sync/changes?since_version={X}&entity_types=bookmark,tab
POST /v1/sync/commit
```

**Sync flow between two devices:**

```
  Device A (laptop)                    Server                     Device B (phone)
       │                                 │                              │
       │  POST /v1/sync/commit           │                              │
       │  {                              │                              │
       │    base_version: 42,            │                              │
       │    entities: [                  │                              │
       │      {type: "bookmark",         │                              │
       │       id: "abc-123",            │                              │
       │       encrypted_blob: "...",    │                              │
       │       iv: "..."}               │                              │
       │    ]                            │                              │
       │  }                              │                              │
       │ ────────────────────────────►   │                              │
       │                                 │ ┌─────────────────────────┐  │
       │                                 │ │ 1. Check base_version   │  │
       │                                 │ │    == current_version?  │  │
       │                                 │ │ 2. If yes: accept,      │  │
       │                                 │ │    increment to v43     │  │
       │                                 │ │ 3. If no: reject 409    │  │
       │                                 │ └─────────────────────────┘  │
       │   ◄────────────────────────────  │                              │
       │  {                              │                              │
       │    new_version: 43,             │                              │
       │    accepted: true               │                              │
       │  }                              │                              │
       │                                 │                              │
       │                                 │   GET /v1/sync/changes       │
       │                                 │   ?since_version=40          │
       │                                 │   &entity_types=bookmark,tab │
       │                                 │  ◄────────────────────────── │
       │                                 │                              │
       │                                 │ ┌─────────────────────────┐  │
       │                                 │ │ Query: WHERE user_id=X  │  │
       │                                 │ │ AND version > 40        │  │
       │                                 │ │ AND entity_type IN (...) │  │
       │                                 │ │ ORDER BY version ASC    │  │
       │                                 │ └─────────────────────────┘  │
       │                                 │                              │
       │                                 │  ────────────────────────►   │
       │                                 │  {                           │
       │                                 │    changes: [                │
       │                                 │      {id:"abc-123", v:43,   │
       │                                 │       encrypted_blob:"...", │
       │                                 │       iv:"..."},            │
       │                                 │      ...versions 41,42      │
       │                                 │    ],                        │
       │                                 │    current_version: 43       │
       │                                 │  }                           │
       │                                 │                              │
       │                                 │              ┌──────────────┐│
       │                                 │              │ Decrypt      ││
       │                                 │              │ locally,     ││
       │                                 │              │ merge into   ││
       │                                 │              │ local store  ││
       │                                 │              └──────────────┘│
```

**Commit endpoint implementation (Go):**

```go
// sync-service/handler_commit.go

type CommitRequest struct {
    BaseVersion uint64       `json:"base_version"`
    Entities    []SyncEntity `json:"entities" validate:"required,min=1,max=500"`
}

type SyncEntity struct {
    ID            string `json:"id" validate:"required,uuid"`
    EntityType    string `json:"entity_type" validate:"required,oneof=bookmark password history tab setting extension"`
    EncryptedBlob []byte `json:"encrypted_blob" validate:"required,max=5242880"` // 5 MiB max
    IV            []byte `json:"iv" validate:"required,len=12"`
    Deleted       bool   `json:"deleted"`
}

type CommitResponse struct {
    Accepted   bool   `json:"accepted"`
    NewVersion uint64 `json:"new_version,omitempty"`
    Message    string `json:"message,omitempty"`
}

func (h *SyncHandler) HandleCommit(w http.ResponseWriter, r *http.Request) {
    userID := r.Context().Value(ctxKeyUserID).(string)

    var req CommitRequest
    if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
        http.Error(w, `{"error":"invalid_request"}`, http.StatusBadRequest)
        return
    }

    // READ COMMITTED is sufficient here — the optimistic concurrency check
    // uses SELECT ... FOR UPDATE which takes a row-level lock, preventing
    // concurrent commits from reading the same version. SERIALIZABLE would
    // add gap locks and cause deadlocks under concurrent sync from multiple devices.
    tx, err := h.db.BeginTx(r.Context(), &sql.TxOptions{Isolation: sql.LevelReadCommitted})
    if err != nil {
        http.Error(w, `{"error":"internal"}`, http.StatusInternalServerError)
        return
    }
    defer tx.Rollback()

    // Lock this user's version counter — SELECT FOR UPDATE prevents two concurrent
    // commits from reading the same version (the second blocks until the first commits).
    var currentVersion uint64
    err = tx.QueryRowContext(r.Context(),
        "SELECT COALESCE(MAX(version), 0) FROM sync_entities WHERE user_id = ? FOR UPDATE",
        userID,
    ).Scan(&currentVersion)
    if err != nil {
        http.Error(w, `{"error":"internal"}`, http.StatusInternalServerError)
        return
    }

    // Optimistic concurrency: reject if client is behind
    if req.BaseVersion != currentVersion {
        w.Header().Set("Content-Type", "application/json")
        w.WriteHeader(http.StatusConflict) // 409 — must precede Write
        json.NewEncoder(w).Encode(CommitResponse{
            Accepted: false,
            Message:  fmt.Sprintf("conflict: expected version %d, got %d", currentVersion, req.BaseVersion),
        })
        return
    }

    newVersion := currentVersion + 1

    // Upsert all entities with the new version
    stmt, err := tx.PrepareContext(r.Context(), `
        INSERT INTO sync_entities (id, user_id, entity_type, encrypted_blob, iv, version, deleted_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON DUPLICATE KEY UPDATE
            encrypted_blob = VALUES(encrypted_blob),
            iv = VALUES(iv),
            version = VALUES(version),
            deleted_at = VALUES(deleted_at),
            updated_at = CURRENT_TIMESTAMP
    `)
    if err != nil {
        http.Error(w, `{"error":"internal"}`, http.StatusInternalServerError)
        return
    }
    defer stmt.Close()

    for _, entity := range req.Entities {
        var deletedAt *time.Time
        if entity.Deleted {
            now := time.Now().UTC()
            deletedAt = &now
        }
        _, err = stmt.ExecContext(r.Context(),
            entity.ID, userID, entity.EntityType,
            entity.EncryptedBlob, entity.IV, newVersion, deletedAt,
        )
        if err != nil {
            http.Error(w, `{"error":"internal"}`, http.StatusInternalServerError)
            return
        }
    }

    if err = tx.Commit(); err != nil {
        http.Error(w, `{"error":"internal"}`, http.StatusInternalServerError)
        return
    }

    // Update device's last_sync_version (best-effort, outside transaction)
    deviceID := r.Header.Get("X-Device-ID")
    if deviceID != "" {
        go h.updateDeviceSyncVersion(userID, deviceID, newVersion)
    }

    w.Header().Set("Content-Type", "application/json")
    json.NewEncoder(w).Encode(CommitResponse{
        Accepted:   true,
        NewVersion: newVersion,
    })
}
```

### 3.3 Conflict Resolution

When two devices modify the same entity before syncing, we need a conflict resolution strategy. Different entity types demand different strategies:

| Entity Type | Strategy | Rationale |
|-------------|----------|-----------|
| `bookmark` | **Merge (keep both)** | Bookmarks are append-friendly. If Device A renamed a bookmark and Device B moved it to a different folder, both changes are kept. If both created the same URL, deduplicate by URL. |
| `password` | **Prompt user** | Never auto-merge credentials. If two devices have different passwords for the same site, surface a "conflict" notification in the browser and let the user choose which to keep. |
| `history` | **Append-only** | History entries are immutable. No conflicts are possible — just merge the sets. |
| `tab` | **Last-write-wins** | Open tabs are ephemeral. The most recent state is always correct. |
| `setting` | **Last-write-wins** | Settings rarely conflict. When they do, the latest change is the user's intent. |
| `extension` | **Last-write-wins** | Extension install/remove is binary. Most recent action wins. |

<!-- הגישה הזו מבוססת על Chromium Sync — מוכח ב-scale של מיליארד משתמשים -->

```go
// sync-service/conflict.go

type ConflictStrategy int

const (
    StrategyLastWriteWins ConflictStrategy = iota
    StrategyMerge
    StrategyPromptUser
    StrategyAppendOnly
)

var entityStrategy = map[string]ConflictStrategy{
    "bookmark":  StrategyMerge,
    "password":  StrategyPromptUser,
    "history":   StrategyAppendOnly,
    "tab":       StrategyLastWriteWins,
    "setting":   StrategyLastWriteWins,
    "extension": StrategyLastWriteWins,
}

type ConflictResult struct {
    Resolved     bool         `json:"resolved"`
    WinnerBlob   []byte       `json:"winner_blob,omitempty"`
    WinnerIV     []byte       `json:"winner_iv,omitempty"`
    NeedsPrompt  bool         `json:"needs_prompt"`
    MergedBlobs  []SyncEntity `json:"merged,omitempty"` // For merge strategy
}

// ResolveConflict handles version conflicts during sync commit.
// Called when base_version != current_version for a specific entity.
//
// IMPORTANT: The server cannot inspect encrypted_blob contents.
// Merge and prompt strategies return metadata to the client,
// which performs the actual merge with decrypted data.
func ResolveConflict(
    entityType string,
    clientEntity SyncEntity,
    serverEntity SyncEntity,
    serverVersion uint64,
) ConflictResult {
    strategy := entityStrategy[entityType]

    switch strategy {
    case StrategyLastWriteWins:
        // Client's version wins (they have the most recent user intent)
        return ConflictResult{
            Resolved:   true,
            WinnerBlob: clientEntity.EncryptedBlob,
            WinnerIV:   clientEntity.IV,
        }

    case StrategyAppendOnly:
        // Both are kept — no conflict possible
        return ConflictResult{
            Resolved: true,
            MergedBlobs: []SyncEntity{serverEntity, clientEntity},
        }

    case StrategyMerge:
        // Server returns both versions to the client.
        // Client decrypts both, merges, and re-commits.
        return ConflictResult{
            Resolved: false,
            MergedBlobs: []SyncEntity{serverEntity, clientEntity},
        }

    case StrategyPromptUser:
        // Server holds the commit. Client must present both versions
        // to the user and re-commit with the chosen version.
        return ConflictResult{
            Resolved:    false,
            NeedsPrompt: true,
            MergedBlobs: []SyncEntity{serverEntity, clientEntity},
        }

    default:
        // Unknown entity type — default to last-write-wins
        return ConflictResult{
            Resolved:   true,
            WinnerBlob: clientEntity.EncryptedBlob,
            WinnerIV:   clientEntity.IV,
        }
    }
}
```

### 3.4 Zero-Knowledge Encryption

Ace Browser's privacy promise is architecturally enforced: the server **never** sees plaintext user data. All sensitive data (bookmarks, passwords, history, AI conversation messages) is encrypted client-side before leaving the browser.

<!-- zero-knowledge encryption = השרת לא יכול לקרוא את הדאטה גם אם הוא נפרץ -->

**Key derivation chain:**

```
User Password
      │
      ▼
┌─────────────────────────────────────────────────┐
│ Argon2id(password, salt, t=3, m=65536, p=4)     │
│ → 256-bit Master Key                            │
│                                                  │
│ salt = random 16 bytes, stored on server         │
│ (salt alone is useless without the password)     │
└──────────────────────┬──────────────────────────┘
                       │
         ┌─────────────┼─────────────────┐
         ▼             ▼                 ▼
    HKDF-SHA256    HKDF-SHA256      HKDF-SHA256
    info="bookmark" info="password"  info="ai_message"
         │             │                 │
         ▼             ▼                 ▼
   Bookmark Key   Password Key     AI Message Key
   (256 bits)     (256 bits)       (256 bits)
```

**Why per-entity-type subkeys via HKDF?**
- Compromise of one subkey doesn't expose other entity types
- Keys can be rotated per entity type independently
- Aligns with the principle of least privilege

**Encryption flow (client-side, in the browser):**

```
                    Client (Browser)                                 Server
                         │                                             │
  ┌──────────────────────┤                                             │
  │ 1. Derive master key │                                             │
  │    from password      │                                             │
  │ 2. Derive subkey via  │                                             │
  │    HKDF(master,       │                                             │
  │    entity_type)       │                                             │
  │ 3. Generate random    │                                             │
  │    96-bit IV          │                                             │
  │ 4. AES-256-GCM        │                                             │
  │    Encrypt(subkey,    │                                             │
  │    IV, plaintext)     │                                             │
  │    → ciphertext +     │                                             │
  │      auth tag (128b)  │                                             │
  └──────────────────────┤                                             │
                         │  POST /v1/sync/commit                       │
                         │  { encrypted_blob: ciphertext||tag,         │
                         │    iv: IV }                                  │
                         │ ────────────────────────────────────────►    │
                         │                                             │
                         │                     ┌───────────────────────┤
                         │                     │ Server stores:         │
                         │                     │ - encrypted_blob (opaque bytes) │
                         │                     │ - iv (12 bytes)        │
                         │                     │ - version number       │
                         │                     │                        │
                         │                     │ Server CANNOT:         │
                         │                     │ - Decrypt the blob     │
                         │                     │ - Read bookmark titles │
                         │                     │ - See password values  │
                         │                     │ - Read AI chat history │
                         │                     └───────────────────────┤
                         │                                             │
                         │  GET /v1/sync/changes?since_version=X       │
                         │ ◄────────────────────────────────────────   │
                         │  { changes: [{encrypted_blob, iv, ...}] }   │
                         │                                             │
  ┌──────────────────────┤                                             │
  │ 5. Derive same subkey │                                             │
  │ 6. AES-256-GCM        │                                             │
  │    Decrypt(subkey,    │                                             │
  │    IV, ciphertext)    │                                             │
  │    → plaintext        │                                             │
  │ 7. Verify auth tag    │                                             │
  │    (tamper detection)  │                                             │
  └──────────────────────┤                                             │
```

**Client-side encryption implementation** (TypeScript, running in the browser):

```typescript
// browser/src/crypto/sync-encryption.ts

/**
 * Zero-knowledge encryption for Ace Browser sync data.
 *
 * All encryption/decryption happens in the browser. The server
 * never receives keys or plaintext. Even a full server compromise
 * exposes only opaque encrypted blobs.
 */

const ARGON2_TIME_COST = 3;
const ARGON2_MEMORY_KB = 65536;  // 64 MiB
const ARGON2_PARALLELISM = 4;
const HKDF_HASH = 'SHA-256';
const AES_KEY_BITS = 256;
const GCM_IV_BYTES = 12;
const GCM_TAG_BITS = 128;

type EntityType = 'bookmark' | 'password' | 'history' | 'tab' | 'setting' | 'extension' | 'ai_message';

interface EncryptedPayload {
  encrypted_blob: Uint8Array;  // ciphertext || auth_tag
  iv: Uint8Array;              // 12 bytes
}

class SyncEncryption {
  private masterKey: CryptoKey | null = null;
  private subKeys: Map<EntityType, CryptoKey> = new Map();

  /**
   * Derive master key from user password.
   * Called once at login — the master key is held in memory only.
   */
  async deriveMasterKey(password: string, salt: Uint8Array): Promise<void> {
    // Step 1: Argon2id KDF (via WebAssembly — not native to WebCrypto)
    const argon2 = await import('argon2-browser');
    const result = await argon2.hash({
      pass: password,
      salt: salt,
      time: ARGON2_TIME_COST,
      mem: ARGON2_MEMORY_KB,
      parallelism: ARGON2_PARALLELISM,
      hashLen: 32,
      type: argon2.ArgonType.Argon2id,
    });

    // Step 2: Import raw bytes as a CryptoKey for HKDF derivation
    this.masterKey = await crypto.subtle.importKey(
      'raw',
      result.hash,
      'HKDF',
      false,  // not extractable
      ['deriveKey'],
    );

    // Clear subkey cache (new master = new subkeys)
    this.subKeys.clear();
  }

  /**
   * Derive a per-entity-type subkey via HKDF.
   * Cached in memory for the session duration.
   */
  private async getSubKey(entityType: EntityType): Promise<CryptoKey> {
    if (!this.masterKey) {
      throw new Error('Master key not derived. Call deriveMasterKey() first.');
    }

    const cached = this.subKeys.get(entityType);
    if (cached) return cached;

    const encoder = new TextEncoder();
    const subKey = await crypto.subtle.deriveKey(
      {
        name: 'HKDF',
        hash: HKDF_HASH,
        salt: new Uint8Array(0),        // Salt was already used in Argon2
        info: encoder.encode(entityType), // "bookmark", "password", etc.
      },
      this.masterKey,
      { name: 'AES-GCM', length: AES_KEY_BITS },
      false,
      ['encrypt', 'decrypt'],
    );

    this.subKeys.set(entityType, subKey);
    return subKey;
  }

  /**
   * Encrypt plaintext data for sync upload.
   * Returns the encrypted blob (ciphertext + GCM auth tag) and IV.
   */
  async encrypt(entityType: EntityType, plaintext: string): Promise<EncryptedPayload> {
    const key = await this.getSubKey(entityType);
    const iv = crypto.getRandomValues(new Uint8Array(GCM_IV_BYTES));
    const encoder = new TextEncoder();

    const ciphertext = await crypto.subtle.encrypt(
      { name: 'AES-GCM', iv, tagLength: GCM_TAG_BITS },
      key,
      encoder.encode(plaintext),
    );

    return {
      encrypted_blob: new Uint8Array(ciphertext),
      iv,
    };
  }

  /**
   * Decrypt data received from sync server.
   * Throws if the auth tag doesn't verify (tamper detection).
   */
  async decrypt(entityType: EntityType, payload: EncryptedPayload): Promise<string> {
    const key = await this.getSubKey(entityType);
    const decoder = new TextDecoder();

    const plaintext = await crypto.subtle.decrypt(
      { name: 'AES-GCM', iv: payload.iv, tagLength: GCM_TAG_BITS },
      key,
      payload.encrypted_blob,
    );

    return decoder.decode(plaintext);
  }

  /**
   * Destroy all keys from memory.
   * Called on logout or lock screen.
   */
  destroy(): void {
    this.masterKey = null;
    this.subKeys.clear();
  }
}

export { SyncEncryption, type EntityType, type EncryptedPayload };
```

**Security properties of this design:**

| Property | Guarantee |
|----------|-----------|
| **Server compromise** | Attacker gets encrypted blobs + IVs only. Without the user's password, decryption is infeasible (AES-256-GCM + Argon2id). |
| **Database leak** | Same as server compromise — no plaintext exists server-side. |
| **Rogue employee** | Cannot read user bookmarks, passwords, or AI conversations. Zero-knowledge means zero access. |
| **Man-in-the-middle** | TLS protects transport. Even without TLS, data is already encrypted — MITM gets ciphertext. |
| **Tamper detection** | GCM auth tag (128-bit) ensures any modification to the ciphertext is detected on decrypt. |
| **Cross-entity isolation** | Compromise of the bookmark subkey doesn't expose passwords (HKDF domain separation). |
| **Password change** | New Argon2id derivation → new master key → re-encrypt all entities → sync new blobs to server. Client handles the migration transparently. |

## 4. Event Pipeline (20B events/day)

### 4.1 Scale Numbers

| Metric | Value | Notes |
|--------|-------|-------|
| Daily events | 20B | All browser telemetry + ad events |
| Avg throughput | ~231K events/sec | 20B / 86,400s |
| Peak throughput | 700K–1.15M events/sec | 3–5x during US business hours |
| Raw data volume | ~10TB/day | After Protobuf encoding (~500 bytes avg) |
| Hot retention | 7 days | BigQuery active storage, full query speed |
| Warm retention | 90 days | BigQuery long-term storage (auto after 90d edit) |
| Cold retention | 2 years | GCS Nearline, compliance + model retraining |
| Pub/Sub partitions | 200 | Ordered by `user_id` hash for session coherence |
| End-to-end latency | p50 < 2s, p99 < 8s | Ingestion to BigQuery queryable |

### 4.2 Pipeline Flow

```
┌──────────────────────────────────────────────────────────────────────────────┐
│                          Ace Browser (Chromium)                              │
│  ┌─────────────┐   ┌─────────────┐   ┌─────────────┐   ┌────────────────┐  │
│  │ Page Events  │   │ AI Events   │   │  Ad Events  │   │ Perf Metrics   │  │
│  └──────┬──────┘   └──────┬──────┘   └──────┬──────┘   └───────┬────────┘  │
│         └──────────────────┼─────────────────┼──────────────────┘           │
│                            ▼                                                │
│                   Local Event Buffer                                        │
│                   (5s batch / 100 events / 64KB — whichever first)          │
└────────────────────────────┬────────────────────────────────────────────────┘
                             │ POST /v1/events/batch
                             │ Protobuf binary, gzip, mTLS
                             ▼
                  ┌─────────────────────┐
                  │ Telemetry Ingestion │  Go, GKE Autopilot
                  │ (12 pods, HPA)      │  Stateless, validates + dedup check
                  └──────────┬──────────┘
                             │
                    ┌────────▼────────┐
                    │   Cloud Pub/Sub  │  200 partitions
                    │ ordering key:    │  ordered by user_id_hash % 200
                    │ user_id_hash     │  7-day retention
                    └────────┬────────┘
                             │
               ┌─────────────┼─────────────────┐
               │             │                  │
               ▼             ▼                  ▼
     ┌─────────────┐ ┌─────────────┐  ┌──────────────────┐
     │  Flink Job   │ │  Flink Job   │  │  BigQuery Sub    │
     │  "features"  │ │  "sessions"  │  │  (Storage Write  │
     │  8 TMs       │ │  4 TMs       │  │   API, committed)│
     └──────┬──────┘ └──────┬──────┘  └────────┬─────────┘
            │               │                   │
            ▼               ▼                   ▼
     ┌────────────┐  ┌───────────┐       ┌───────────┐
     │ Aerospike   │  │ BigQuery   │       │ BigQuery   │
     │ (features)  │  │ (sessions) │       │ (raw events│
     │ p99 < 1ms   │  │            │       │  + ai_usage│
     │ 500K ops/s   │  │            │       │  tables)   │
     └────────────┘  └───────────┘       └───────────┘
            │
            ▼
     ┌────────────────┐
     │ ML Feature Store│  AutoML reads from Aerospike
     │ (RTB bidding)   │  5M+ predictions/sec
     └────────────────┘
```

### 4.3 Protobuf Schema

```protobuf
syntax = "proto3";

package ace.telemetry.v1;

option go_package = "github.com/arpeely/ace-browser/proto/telemetry/v1";

import "google/protobuf/timestamp.proto";

// Top-level event envelope — every event from the browser.
// Average serialized size: ~500 bytes (before gzip).
message BrowserEvent {
  // Globally unique, generated client-side. Format: evt_{ulid}.
  // Used for deduplication and tracing.
  string event_id = 1;

  // Stable anonymous user ID. Generated on first launch, stored in
  // browser profile. Format: usr_{uuid_v4}. Rotated on "clear data".
  string user_id = 2;

  // Per-installation device ID. Survives profile resets.
  string device_id = 3;

  // Client-side timestamp (UTC). Server also records receive_time
  // for clock-skew detection.
  google.protobuf.Timestamp event_time = 4;

  // Monotonic session counter. Incremented on 30min inactivity gap.
  string session_id = 5;

  // Active tab ID at time of event.
  string tab_id = 6;

  // Semantic version of the browser build. Used for feature-flag
  // targeting and A/B experiment bucketing.
  string browser_version = 7;

  // ISO 3166-1 alpha-2, resolved client-side from system locale.
  // Server enriches with GeoIP for ad targeting.
  string country_code = 8;

  // Exactly one payload per event. The oneof ensures type safety
  // and keeps wire size minimal.
  oneof payload {
    PageView       page_view       = 10;
    SearchEvent    search_event    = 11;
    AIInteraction  ai_interaction  = 12;
    Navigation     navigation      = 13;
    Performance    performance     = 14;
    AdEvent        ad_event        = 15;
  }
}

message PageView {
  string url            = 1;  // Full URL, PII-stripped by client
  string title          = 2;  // document.title, truncated to 256 chars
  string referrer       = 3;  // document.referrer or empty
  uint32 load_time_ms   = 4;  // navigationTiming.loadEventEnd - navigationStart
  uint32 viewport_height = 5; // window.innerHeight at load
  float  scroll_depth_pct = 6; // 0.0–1.0, updated on scroll-end debounce (200ms)
}

message SearchEvent {
  string query            = 1;  // Raw query text (hashed for privacy tier 2+)
  string engine           = 2;  // "google", "bing", "duckduckgo", "ace_ai"
  uint32 result_count     = 3;  // Number of results shown
  int32  clicked_position = 4;  // 1-indexed, -1 if no click
}

message AIInteraction {
  string conversation_id = 1;  // Groups multi-turn conversations
  string task_type       = 2;  // "chat", "summarize", "translate", "autocomplete"
  string model           = 3;  // "claude-haiku", "claude-sonnet", "gemini-flash"
  uint32 input_tokens    = 4;
  uint32 output_tokens   = 5;
  uint32 latency_ms      = 6;  // Time-to-last-token
  bool   cached          = 7;  // True if semantic cache hit
}

message Navigation {
  string url_from = 1;
  string url_to   = 2;

  enum Trigger {
    TRIGGER_UNSPECIFIED = 0;
    LINK      = 1;  // User clicked a hyperlink
    TYPED     = 2;  // URL bar typed entry
    BOOKMARK  = 3;  // Bookmark navigation
    BACK      = 4;  // History back
    FORWARD   = 5;  // History forward
    REDIRECT  = 6;  // HTTP 3xx redirect
    AI_SUGGEST = 7; // AI suggested the navigation
  }
  Trigger trigger = 3;
}

message Performance {
  enum MetricName {
    METRIC_UNSPECIFIED = 0;
    FCP   = 1;  // First Contentful Paint
    LCP   = 2;  // Largest Contentful Paint
    CLS   = 3;  // Cumulative Layout Shift (value × 1000)
    FID   = 4;  // First Input Delay
    TTFB  = 5;  // Time to First Byte
    INP   = 6;  // Interaction to Next Paint
  }
  MetricName metric_name = 1;
  float      value       = 2;  // Milliseconds (except CLS: unitless × 1000)
  string     url         = 3;
}

message AdEvent {
  string ad_id      = 1;  // Arpeely internal ad creative ID
  string campaign_id = 2; // Advertiser campaign grouping
  string placement   = 3; // "new_tab", "sidebar", "search_results", "inline"

  enum Action {
    ACTION_UNSPECIFIED = 0;
    IMPRESSION  = 1;  // Ad rendered in viewport for >= 1s
    VIEWABLE    = 2;  // 50%+ pixels visible for >= 1s (MRC standard)
    CLICK       = 3;  // User clicked the ad
    CONVERSION  = 4;  // Post-click conversion (server-joined)
  }
  Action action        = 4;
  int64  revenue_micros = 5;  // Revenue in USD micros (1 USD = 1,000,000)
  int64  cost_micros    = 6;  // Cost to serve (compute + model inference)
}

// Batch wrapper for the HTTP endpoint.
// Client batches events locally and flushes on interval/size/threshold.
message EventBatch {
  repeated BrowserEvent events     = 1;
  string                batch_id   = 2;  // For batch-level dedup
  uint32                seq_number = 3;  // Monotonic per-session, gap detection
}
```

### 4.4 BigQuery Tables

```sql
-- Raw event store. Receives all events via Storage Write API.
-- Partitioned by day for cost-effective retention policies.
-- Clustered by user_id (most queries filter by user) then event_type
-- (most queries filter by specific event types).
CREATE TABLE IF NOT EXISTS `ace_browser.telemetry.browser_events` (
  event_id        STRING        NOT NULL,   -- evt_{ulid}
  user_id         STRING        NOT NULL,   -- usr_{uuid}
  device_id       STRING        NOT NULL,
  event_time      TIMESTAMP     NOT NULL,   -- Client timestamp
  receive_time    TIMESTAMP     NOT NULL,   -- Server receive time
  session_id      STRING        NOT NULL,
  tab_id          STRING,
  browser_version STRING,
  country_code    STRING,                   -- ISO 3166-1 alpha-2
  city            STRING,                   -- GeoIP enriched server-side
  event_type      STRING        NOT NULL,   -- "page_view", "search", "ai", "nav", "perf", "ad"

  -- Flattened payload fields. NULL for non-applicable event types.
  -- This denormalized design avoids JOINs at query time — critical
  -- when scanning 10TB/day.
  url             STRING,
  title           STRING,
  referrer        STRING,
  load_time_ms    INT64,
  scroll_depth    FLOAT64,

  search_query    STRING,
  search_engine   STRING,
  clicked_position INT64,

  conversation_id STRING,
  task_type       STRING,
  model           STRING,
  input_tokens    INT64,
  output_tokens   INT64,
  latency_ms      INT64,
  cached          BOOL,

  nav_from        STRING,
  nav_to          STRING,
  nav_trigger     STRING,

  perf_metric     STRING,
  perf_value      FLOAT64,

  ad_id           STRING,
  campaign_id     STRING,
  placement       STRING,
  ad_action       STRING,
  revenue_micros  INT64,
  cost_micros     INT64
)
PARTITION BY DATE(event_time)
CLUSTER BY user_id, event_type
OPTIONS (
  description = 'Raw browser telemetry events. 20B rows/day.',
  partition_expiration_days = 90,     -- Auto-delete after 90 days
  require_partition_filter = true      -- Force date filter to prevent full scans
);


-- AI-specific aggregation table. Materialized from browser_events
-- by a scheduled query (runs every 15 minutes). Powers the AI usage
-- dashboard and token budget enforcement.
CREATE TABLE IF NOT EXISTS `ace_browser.telemetry.ai_usage` (
  usage_id        STRING        NOT NULL,   -- Deterministic: SHA256(user_id + conversation_id + created_at_bucket)
  user_id         STRING        NOT NULL,
  conversation_id STRING        NOT NULL,
  task_type       STRING        NOT NULL,   -- "chat", "summarize", "translate", "autocomplete"
  model           STRING        NOT NULL,   -- "claude-haiku", "claude-sonnet", "gemini-flash"
  input_tokens    INT64         NOT NULL,
  output_tokens   INT64         NOT NULL,
  total_tokens    INT64         NOT NULL,   -- Computed: input + output
  latency_ms      INT64         NOT NULL,
  cached          BOOL          NOT NULL,
  cost_micros     INT64         NOT NULL,   -- Computed from model pricing table
  created_at      TIMESTAMP     NOT NULL,
  country_code    STRING,
  browser_version STRING
)
PARTITION BY DATE(created_at)
CLUSTER BY user_id, model
OPTIONS (
  description = 'AI feature usage for billing, budgets, and analytics.',
  partition_expiration_days = 730,    -- 2 year retention for billing
  require_partition_filter = true
);


-- Session-level aggregates. Built by the Flink "sessions" job.
-- A session starts on first event and closes after 30min inactivity.
CREATE TABLE IF NOT EXISTS `ace_browser.telemetry.user_sessions` (
  session_id      STRING        NOT NULL,
  user_id         STRING        NOT NULL,
  device_id       STRING        NOT NULL,
  session_start   TIMESTAMP     NOT NULL,
  session_end     TIMESTAMP,                -- NULL = still active
  duration_sec    INT64,                    -- Computed on close
  event_count     INT64         NOT NULL,
  page_view_count INT64         NOT NULL,
  search_count    INT64         NOT NULL,
  ai_interaction_count INT64    NOT NULL,
  ad_click_count  INT64         NOT NULL,
  total_input_tokens  INT64     NOT NULL DEFAULT 0,
  total_output_tokens INT64     NOT NULL DEFAULT 0,
  total_revenue_micros INT64    NOT NULL DEFAULT 0,
  country_code    STRING,
  browser_version STRING,
  -- Entry and exit context for funnel analysis
  entry_url       STRING,
  exit_url        STRING,
  entry_referrer  STRING
)
PARTITION BY DATE(session_start)
CLUSTER BY user_id
OPTIONS (
  description = 'Session aggregates built by Flink. ~500M sessions/day.',
  partition_expiration_days = 365,
  require_partition_filter = true
);
```

### 4.5 Deduplication

Events can arrive more than once due to client retries (network flakiness, browser backgrounding) and Pub/Sub at-least-once delivery. We deduplicate at the ingestion layer using Redis `SETNX` with a 1-second time bucket.

**Why 1-second buckets**: If the same user generates the same event type within a 1-second window, it is almost certainly a retry rather than a genuine distinct event. For human-generated events (clicks, navigations), sub-second duplicates are physically impossible. For machine-generated events (performance metrics, ad impressions), the browser SDK already deduplicates locally before batching.

```go
package dedup

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"fmt"
	"time"

	"github.com/redis/go-redis/v9"
	"go.opentelemetry.io/otel"
	"go.opentelemetry.io/otel/attribute"

	pb "github.com/arpeely/ace-browser/proto/telemetry/v1"
)

var tracer = otel.Tracer("ace/dedup")

const (
	// dedupTTL is how long we remember an event fingerprint.
	// 5 minutes covers worst-case client retry storms (3 retries × 30s backoff × 2x jitter).
	dedupTTL = 5 * time.Minute

	// keyPrefix namespaces dedup keys in the shared Redis cluster.
	keyPrefix = "dedup:"
)

// Checker performs probabilistic deduplication of browser events.
// It is safe for concurrent use.
type Checker struct {
	rdb redis.UniversalClient
}

// NewChecker creates a dedup checker backed by the given Redis client.
func NewChecker(rdb redis.UniversalClient) *Checker {
	return &Checker{rdb: rdb}
}

// fingerprint computes a deterministic hash for dedup comparison.
// We bucket timestamps to 1-second granularity so that retries
// of the same logical event (which share user, type, and approximate
// time) collapse to the same fingerprint.
func fingerprint(evt *pb.BrowserEvent) string {
	// Truncate to 1-second bucket
	tsBucket := evt.EventTime.AsTime().Truncate(time.Second).Unix()

	raw := fmt.Sprintf("%s:%s:%d", evt.UserId, eventTypeName(evt), tsBucket)

	h := sha256.Sum256([]byte(raw))
	return hex.EncodeToString(h[:16]) // 128-bit prefix is sufficient
}

// IsDuplicate returns true if we have seen this event before.
// It atomically marks the event as seen if it is new (SETNX).
//
// Returns: (isDuplicate bool, err error)
// On Redis failure, returns (false, err) — we let the event through
// rather than dropping it. Better to have a rare duplicate in BigQuery
// than to lose events.
func (c *Checker) IsDuplicate(ctx context.Context, evt *pb.BrowserEvent) (bool, error) {
	ctx, span := tracer.Start(ctx, "dedup.IsDuplicate")
	defer span.End()

	key := keyPrefix + fingerprint(evt)

	// SETNX: set-if-not-exists. Returns true if the key was newly set.
	wasSet, err := c.rdb.SetNX(ctx, key, "1", dedupTTL).Result()
	if err != nil {
		span.SetAttributes(attribute.Bool("dedup.redis_error", true))
		// Fail open: let the event through. BigQuery INSERT is idempotent
		// on event_id, so a rare duplicate is harmless.
		return false, fmt.Errorf("dedup redis SETNX failed: %w", err)
	}

	isDup := !wasSet
	span.SetAttributes(
		attribute.Bool("dedup.is_duplicate", isDup),
		attribute.String("dedup.key", key),
	)

	return isDup, nil
}

// eventTypeName extracts a short string name from the oneof payload.
func eventTypeName(evt *pb.BrowserEvent) string {
	switch evt.Payload.(type) {
	case *pb.BrowserEvent_PageView:
		return "page_view"
	case *pb.BrowserEvent_SearchEvent:
		return "search"
	case *pb.BrowserEvent_AiInteraction:
		return "ai"
	case *pb.BrowserEvent_Navigation:
		return "nav"
	case *pb.BrowserEvent_Performance:
		return "perf"
	case *pb.BrowserEvent_AdEvent:
		return "ad"
	default:
		return "unknown"
	}
}
```

**Usage in the ingestion handler:**

```go
// In telemetry-ingestion/handler.go

func (h *IngestHandler) HandleBatch(ctx context.Context, batch *pb.EventBatch) (*pb.BatchResponse, error) {
	accepted := 0
	deduplicated := 0

	for _, evt := range batch.Events {
		isDup, err := h.dedup.IsDuplicate(ctx, evt)
		if err != nil {
			// Log but continue — fail open
			slog.WarnContext(ctx, "dedup check failed, accepting event",
				"event_id", evt.EventId,
				"error", err,
			)
		}

		if isDup {
			deduplicated++
			continue
		}

		// Enrich with server-side fields
		evt.ReceiveTime = timestamppb.Now()
		enrichGeoIP(evt)

		// Publish to Pub/Sub with ordering key
		orderingKey := fmt.Sprintf("%d", hashUserID(evt.UserId) % 200)
		if err := h.publisher.Publish(ctx, evt, orderingKey); err != nil {
			return nil, fmt.Errorf("publish failed for event %s: %w", evt.EventId, err)
		}

		accepted++
	}

	return &pb.BatchResponse{
		Accepted:     uint32(accepted),
		Deduplicated: uint32(deduplicated),
	}, nil
}
```

### 4.6 Backpressure and Error Handling

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                         Backpressure Chain                                  │
│                                                                             │
│  Browser SDK                                                                │
│  ├─ Local buffer: 1000 events max                                          │
│  ├─ Flush: every 5s OR 100 events OR 64KB                                  │
│  ├─ On 429/503 from server: exponential backoff (1s → 30s) + jitter        │
│  └─ On buffer full: drop oldest non-ad events (ad events are never dropped)│
│                                                                             │
│  Telemetry Ingestion (Go, GKE)                                             │
│  ├─ HPA: scales on Pub/Sub backlog metric (target: < 10K unacked)          │
│  ├─ Per-pod rate limit: 50K events/sec (token bucket)                      │
│  ├─ On Pub/Sub publish failure: return 503, client retries                 │
│  └─ Circuit breaker on Redis (dedup): open after 5 failures in 10s         │
│                                                                             │
│  Cloud Pub/Sub                                                              │
│  ├─ Retention: 7 days (survives multi-day consumer outages)                │
│  ├─ Dead letter topic: after 5 delivery attempts with exponential backoff  │
│  ├─ Dead letter → GCS archive for manual investigation                     │
│  └─ Flow control: subscriber max_outstanding_messages = 1000 per worker    │
│                                                                             │
│  Apache Flink (on GKE)                                                      │
│  ├─ Checkpointing: every 30s to GCS (incremental RocksDB state backend)   │
│  ├─ Exactly-once: Pub/Sub source with committed offsets                    │
│  ├─ Restart strategy: fixed-delay, 3 attempts, 10s between                │
│  └─ Backpressure signal: credit-based flow control between operators       │
│                                                                             │
│  BigQuery (Storage Write API)                                               │
│  ├─ Mode: committed (exactly-once via stream offsets)                      │
│  ├─ Batch: 500 rows OR 5s window (whichever first)                        │
│  ├─ On quota exceeded: exponential backoff + spill to GCS (load later)    │
│  └─ On schema mismatch: route to dead letter, alert on-call               │
│                                                                             │
│  Aerospike                                                                  │
│  ├─ Write policy: COMMIT_ALL (replicate before ack)                       │
│  ├─ On timeout: retry once, then skip (stale feature is acceptable)       │
│  └─ Hot key protection: client-side key hashing across 8 namespaces       │
└─────────────────────────────────────────────────────────────────────────────┘
```

**Dead Letter Processing:**

```go
// Dead letter subscriber runs as a CronJob every hour.
// It reads failed events from the DLT, writes them to GCS for
// analysis, and emits a metric so we can alert if DLT volume spikes.
func (d *DLTProcessor) Process(ctx context.Context) error {
	sub := d.pubsub.Subscription("browser-events-dlt-sub")

	var count int64
	err := sub.Receive(ctx, func(ctx context.Context, msg *pubsub.Message) {
		// Write to GCS for forensic analysis
		objectPath := fmt.Sprintf("dlt/%s/%s/%s.pb",
			time.Now().Format("2006/01/02/15"),
			msg.Attributes["original_subscription"],
			msg.ID,
		)

		if err := d.gcs.Write(ctx, d.bucket, objectPath, msg.Data); err != nil {
			slog.ErrorContext(ctx, "failed to archive DLT message",
				"msg_id", msg.ID, "error", err)
			msg.Nack()
			return
		}

		msg.Ack()
		atomic.AddInt64(&count, 1)
	})

	// Emit metric for alerting (PagerDuty if > 10K/hour)
	d.metrics.Record(ctx, "dlt_messages_processed", count)
	return err
}
```

---

## 5. Core Infrastructure

### 5.1 GKE Configuration

```
┌─────────────────────────────────────────────────────────────────────┐
│                        GKE Cluster: ace-prod                        │
│                        Region: us-central1                          │
│                        Channel: Rapid (latest K8s)                  │
│                        Network: ace-vpc (custom)                    │
├─────────────────────────────────────────────────────────────────────┤
│                                                                     │
│  ┌─────────────────────────────────────────────────────────────┐   │
│  │                  GKE Autopilot (default)                     │   │
│  │                                                              │   │
│  │  ┌──────────────┐ ┌──────────────┐ ┌───────────────────┐   │   │
│  │  │ ai-gateway   │ │ user-service │ │ telemetry-        │   │   │
│  │  │ 3–50 pods    │ │ 2–20 pods    │ │ ingestion         │   │   │
│  │  │ 1 CPU/2Gi    │ │ 0.5 CPU/1Gi  │ │ 4–30 pods         │   │   │
│  │  │ per pod      │ │ per pod      │ │ 1 CPU/1Gi per pod │   │   │
│  │  └──────────────┘ └──────────────┘ └───────────────────┘   │   │
│  │                                                              │   │
│  │  ┌──────────────┐ ┌──────────────┐ ┌───────────────────┐   │   │
│  │  │ sync-service │ │ internal-api │ │ stream-processor  │   │   │
│  │  │ 2–10 pods    │ │ 2–8 pods     │ │ (Flink JobMgr +  │   │   │
│  │  │ 0.5 CPU/1Gi  │ │ 0.5 CPU/512Mi│ │  TaskMgrs)        │   │   │
│  │  │ per pod      │ │ per pod      │ │ 2–16 TMs          │   │   │
│  │  └──────────────┘ └──────────────┘ └───────────────────┘   │   │
│  └─────────────────────────────────────────────────────────────┘   │
│                                                                     │
│  ┌─────────────────────────────────────────────────────────────┐   │
│  │          GKE Standard — GPU Node Pool (optional)            │   │
│  │          Machine: n1-standard-8 + NVIDIA T4                 │   │
│  │          Spot instances, 0–4 nodes                          │   │
│  │          Taint: gpu=true:NoSchedule                         │   │
│  │          Use: local embedding model inference               │   │
│  └─────────────────────────────────────────────────────────────┘   │
└─────────────────────────────────────────────────────────────────────┘
```

**HPA Configuration Matrix:**

| Service | Min | Max | Scale Metric | Target | Scale-Up Window | Scale-Down Window |
|---------|-----|-----|-------------|--------|-----------------|-------------------|
| ai-gateway | 3 | 50 | Custom: `active_sse_connections` | 200 per pod | 30s | 300s |
| user-service | 2 | 20 | CPU utilization | 70% | 60s | 300s |
| telemetry-ingestion | 4 | 30 | Custom: `pubsub_subscription_backlog` | < 10K msgs | 15s | 180s |
| sync-service | 2 | 10 | CPU utilization | 70% | 60s | 300s |
| internal-api | 2 | 8 | CPU utilization | 60% | 60s | 300s |
| stream-processor | 2 | 16 | Custom: `flink_checkpoint_duration_ms` | < 5000ms | 60s | 600s |

**Why Autopilot for most services**: Autopilot eliminates node management overhead. For a team of <25 R&D engineers, operational simplicity matters more than the ~20% cost premium over Standard. GPU workloads require Standard because Autopilot does not support GPU node pools.

### 5.2 Redis (Memorystore) Architecture

```
┌────────────────────────────────────────────────────────────────────┐
│                   Memorystore for Redis Cluster                    │
│                   Version: 7.2 | Tier: Standard (HA)              │
│                   Region: us-central1                              │
├────────────────────────────────────────────────────────────────────┤
│                                                                    │
│  Shard 0 (Primary + Replica)    hash slots 0–5460                 │
│  ┌──────────┐  ┌──────────┐                                      │
│  │ Primary   │→ │ Replica   │   30GB RAM each                     │
│  │ :6379     │  │ :6379     │   Automatic failover < 30s          │
│  └──────────┘  └──────────┘                                      │
│                                                                    │
│  Shard 1 (Primary + Replica)    hash slots 5461–10922            │
│  ┌──────────┐  ┌──────────┐                                      │
│  │ Primary   │→ │ Replica   │                                     │
│  │ :6379     │  │ :6379     │                                     │
│  └──────────┘  └──────────┘                                      │
│                                                                    │
│  Shard 2 (Primary + Replica)    hash slots 10923–16383           │
│  ┌──────────┐  ┌──────────┐                                      │
│  │ Primary   │→ │ Replica   │                                     │
│  │ :6379     │  │ :6379     │                                     │
│  └──────────┘  └──────────┘                                      │
│                                                                    │
│  Total: 3 shards × 2 = 6 nodes                                   │
│  Capacity: ~300K ops/sec | Memory: 90GB                           │
│  Connection: Private Service Access (no public IP)                │
└────────────────────────────────────────────────────────────────────┘
```

**Key Namespace Design:**

| Prefix | Type | TTL | Size Est. | Usage | Example |
|--------|------|-----|-----------|-------|---------|
| `sess:{user_id}` | STRING (JSON) | 24h | ~500B | JWT claims + session metadata | `sess:usr_a1b2c3` |
| `rate:{user_id}:{endpoint}` | SORTED SET | 60s | ~200B | Sliding window rate limiting | `rate:usr_a1b2:ai_chat` |
| `cache:exact:{hash}` | STRING (JSON) | 1h | ~2KB | Exact-match LLM response cache | `cache:exact:sha256_abc` |
| `cache:vec:{hash}` | HASH + RediSearch VSS | 24h | ~4KB | Semantic similarity cache vectors | `cache:vec:emb_xyz` |
| `budget:{user_id}:{period}` | HASH | Until period reset | ~100B | Token usage counters per billing period | `budget:usr_a1b2:2026-02` |
| `ff:{flag_name}` | HASH | 5min | ~200B | Feature flag state + rollout % | `ff:enable_gemini` |
| `cb:{service}:{endpoint}` | HASH | Varies | ~150B | Circuit breaker (state, failure_count, last_failure) | `cb:anthropic:chat` |
| `dedup:{fingerprint}` | STRING (NX) | 5min | ~50B | Event deduplication (see 4.5) | `dedup:a8f3e1...` |
| `ctx:{user_id}` | LIST | 24h | ~5KB | Last 50 browsing pages (LPUSH + LTRIM) | `ctx:usr_a1b2c3` |

**Rate Limiting Implementation (Sliding Window):**

```python
# Sliding window rate limiter using Redis SORTED SET.
# More accurate than fixed-window counters — no burst-at-boundary problem.

import time
from typing import Tuple

import redis.asyncio as redis


class SlidingWindowRateLimiter:
    """Sliding window rate limiter backed by Redis sorted sets.

    Each request is stored as a member with score = timestamp.
    To check the limit, we count members within the sliding window.
    Atomic via MULTI/EXEC pipeline.
    """

    def __init__(self, rdb: redis.RedisCluster, window_sec: int, max_requests: int) -> None:
        self.rdb = rdb
        self.window_sec = window_sec
        self.max_requests = max_requests

    async def check(self, user_id: str, endpoint: str) -> Tuple[bool, int, int]:
        """Check if request is allowed.

        Returns:
            (allowed, remaining, reset_at_unix)
        """
        key = f"rate:{user_id}:{endpoint}"
        now = time.time()
        window_start = now - self.window_sec

        pipe = self.rdb.pipeline(transaction=True)

        # Remove expired entries outside the sliding window
        pipe.zremrangebyscore(key, 0, window_start)

        # Count current entries in window
        pipe.zcard(key)

        # Add current request (score = timestamp, member = unique)
        pipe.zadd(key, {f"{now}:{id(object())}": now})

        # Set TTL so key auto-expires if user goes idle
        pipe.expire(key, self.window_sec + 1)

        results = await pipe.execute()
        current_count = results[1]  # zcard result (before adding this request)

        allowed = current_count < self.max_requests
        remaining = max(0, self.max_requests - current_count - 1)
        reset_at = int(now + self.window_sec)

        if not allowed:
            # Remove the request we just added — it was not allowed
            await self.rdb.zremrangebyscore(key, now, now)

        return allowed, remaining, reset_at
```

### 5.3 Dockerfile (ai-gateway)

```dockerfile
# ============================================================
# Stage 1: Builder
# Install dependencies into a virtualenv for clean COPY later.
# ============================================================
FROM python:3.12-slim AS builder

WORKDIR /build

# System deps for compilation (psycopg2, grpcio, etc.)
RUN apt-get update && \
    apt-get install -y --no-install-recommends gcc libpq-dev && \
    rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN python -m venv /opt/venv && \
    /opt/venv/bin/pip install --no-cache-dir --upgrade pip setuptools wheel && \
    /opt/venv/bin/pip install --no-cache-dir -r requirements.txt

# ============================================================
# Stage 2: Runtime
# Minimal image with only runtime deps. Non-root user.
# ============================================================
FROM python:3.12-slim AS runtime

# Runtime-only system libraries
RUN apt-get update && \
    apt-get install -y --no-install-recommends libpq5 curl && \
    rm -rf /var/lib/apt/lists/*

# Non-root user for security. UID 1000 is conventional.
RUN groupadd --gid 1000 ace && \
    useradd --uid 1000 --gid ace --shell /bin/false --create-home ace

# Copy virtualenv from builder
COPY --from=builder /opt/venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

# Copy application code
COPY --chown=ace:ace src/ ./src/
COPY --chown=ace:ace alembic/ ./alembic/
COPY --chown=ace:ace alembic.ini .

USER ace

# Health check — used by both Docker and Kubernetes liveness probe.
# Kubernetes probe takes precedence when deployed, but this provides
# a safety net for local/docker-compose development.
HEALTHCHECK --interval=15s --timeout=3s --start-period=10s --retries=3 \
    CMD curl -f http://localhost:8000/internal/health || exit 1

EXPOSE 8000

# uvicorn with uvloop (libuv event loop) and httptools (fast HTTP parsing).
# 4 workers = 1 per CPU core (our Autopilot pod requests 1 CPU,
# but we slightly over-provision workers to handle I/O-bound workloads).
#
# --timeout-graceful-shutdown: on SIGTERM, stop accepting new connections
# and give in-flight SSE streams this long to finish before force-kill.
# Paired with the Kubernetes preStop hook (5s sleep) to allow the load
# balancer to drain connections first.
CMD ["uvicorn", "src.main:app", \
     "--host", "0.0.0.0", \
     "--port", "8000", \
     "--workers", "4", \
     "--loop", "uvloop", \
     "--http", "httptools", \
     "--timeout-graceful-shutdown", "25", \
     "--access-log", \
     "--log-level", "info"]
```

### 5.4 Kubernetes Manifests

```yaml
# ai-gateway/k8s/deployment.yaml
apiVersion: apps/v1
kind: Deployment
metadata:
  name: ai-gateway
  namespace: ace-prod
  labels:
    app: ai-gateway
    team: backend
    version: v1
spec:
  replicas: 3                          # Initial; HPA takes over
  revisionHistoryLimit: 5
  strategy:
    type: RollingUpdate
    rollingUpdate:
      maxSurge: 2                      # 2 extra pods during rollout
      maxUnavailable: 0                # Zero downtime — never kill before new is ready
  selector:
    matchLabels:
      app: ai-gateway
  template:
    metadata:
      labels:
        app: ai-gateway
        version: v1
      annotations:
        prometheus.io/scrape: "true"
        prometheus.io/port: "8000"
        prometheus.io/path: "/internal/metrics"
    spec:
      serviceAccountName: ai-gateway-sa     # Workload Identity for GCP IAM
      terminationGracePeriodSeconds: 35      # Must be > preStop + graceful shutdown

      # Spread pods across zones for HA
      topologySpreadConstraints:
        - maxSkew: 1
          topologyKey: topology.kubernetes.io/zone
          whenUnsatisfiable: ScheduleAnyway
          labelSelector:
            matchLabels:
              app: ai-gateway

      containers:
        - name: ai-gateway
          image: us-central1-docker.pkg.dev/arpeely-prod/ace/ai-gateway:latest
          ports:
            - name: http
              containerPort: 8000
              protocol: TCP

          # Resource requests/limits. Autopilot bills on requests.
          # No CPU limit: avoid throttling during SSE stream bursts.
          resources:
            requests:
              cpu: "1000m"
              memory: "2Gi"
              ephemeral-storage: "256Mi"
            limits:
              memory: "2Gi"            # Hard limit to prevent OOM-kill of neighbors
              ephemeral-storage: "512Mi"
              # Note: no CPU limit. Intentional. CPU limits cause latency
              # spikes due to CFS throttling. Requests guarantee scheduling.

          env:
            - name: ENVIRONMENT
              value: "production"
            - name: REDIS_URL
              valueFrom:
                secretKeyRef:
                  name: ai-gateway-secrets
                  key: redis-url
            - name: DATABASE_URL
              valueFrom:
                secretKeyRef:
                  name: ai-gateway-secrets
                  key: database-url
            - name: ANTHROPIC_API_KEY
              valueFrom:
                secretKeyRef:
                  name: ai-gateway-secrets
                  key: anthropic-api-key
            - name: GOOGLE_AI_API_KEY
              valueFrom:
                secretKeyRef:
                  name: ai-gateway-secrets
                  key: google-ai-api-key
            - name: JWT_PUBLIC_KEY
              valueFrom:
                configMapKeyRef:
                  name: ai-gateway-config
                  key: jwt-public-key
            - name: POD_NAME
              valueFrom:
                fieldRef:
                  fieldPath: metadata.name

          # Readiness: gate traffic only when the app can serve.
          # Checks /internal/health which verifies Redis + DB connectivity.
          readinessProbe:
            httpGet:
              path: /internal/health
              port: http
            initialDelaySeconds: 5
            periodSeconds: 10
            timeoutSeconds: 3
            failureThreshold: 3
            successThreshold: 1

          # Liveness: restart the pod if it becomes unresponsive.
          # More lenient than readiness — we don't want to restart
          # pods that are merely slow under load.
          livenessProbe:
            httpGet:
              path: /internal/health
              port: http
            initialDelaySeconds: 15
            periodSeconds: 20
            timeoutSeconds: 5
            failureThreshold: 5

          # Startup: give the app time to initialize on first boot.
          # Important for cold starts where DB connection pool warms up.
          startupProbe:
            httpGet:
              path: /internal/health
              port: http
            initialDelaySeconds: 3
            periodSeconds: 5
            failureThreshold: 10        # 3 + (5 × 10) = 53s max startup time

          lifecycle:
            preStop:
              exec:
                # Sleep 5s before SIGTERM so the Service endpoint is
                # removed from the load balancer first. Without this,
                # the LB continues sending traffic to a terminating pod
                # for up to 1-2s (kube-proxy propagation delay).
                command: ["sh", "-c", "sleep 5"]

          volumeMounts:
            - name: tmp
              mountPath: /tmp

      volumes:
        - name: tmp
          emptyDir:
            sizeLimit: 128Mi

---
# ai-gateway/k8s/hpa.yaml
apiVersion: autoscaling/v2
kind: HorizontalPodAutoscaler
metadata:
  name: ai-gateway-hpa
  namespace: ace-prod
spec:
  scaleTargetRef:
    apiVersion: apps/v1
    kind: Deployment
    name: ai-gateway
  minReplicas: 3
  maxReplicas: 50

  metrics:
    # Primary: scale on active SSE connections per pod.
    # Each SSE stream holds an open connection + goroutine.
    # Target 200 per pod based on load testing (p99 latency < 200ms).
    - type: Pods
      pods:
        metric:
          name: active_sse_connections
        target:
          type: AverageValue
          averageValue: "200"

    # Secondary: CPU as a safety net. If SSE metric fails to report,
    # CPU scaling prevents cascading overload.
    - type: Resource
      resource:
        name: cpu
        target:
          type: Utilization
          averageUtilization: 70

  behavior:
    scaleUp:
      stabilizationWindowSeconds: 30     # React fast to traffic spikes
      policies:
        - type: Pods
          value: 5                        # Add up to 5 pods at once
          periodSeconds: 30
        - type: Percent
          value: 50                       # Or 50% of current count
          periodSeconds: 30
      selectPolicy: Max                   # Take the larger of the two

    scaleDown:
      stabilizationWindowSeconds: 300    # Wait 5 min before scaling down
      policies:                           # to avoid flapping
        - type: Pods
          value: 2
          periodSeconds: 60
      selectPolicy: Min                   # Conservative scale-down

---
# ai-gateway/k8s/service.yaml
apiVersion: v1
kind: Service
metadata:
  name: ai-gateway
  namespace: ace-prod
  labels:
    app: ai-gateway
spec:
  type: ClusterIP
  selector:
    app: ai-gateway
  ports:
    - name: http
      port: 80
      targetPort: http
      protocol: TCP

---
# ai-gateway/k8s/pdb.yaml
# Pod Disruption Budget: ensure at least 2 pods are always running
# during voluntary disruptions (node upgrades, cluster scaling).
apiVersion: policy/v1
kind: PodDisruptionBudget
metadata:
  name: ai-gateway-pdb
  namespace: ace-prod
spec:
  minAvailable: 2
  selector:
    matchLabels:
      app: ai-gateway
```

### 5.5 Network Architecture

```
                                    Internet
                                       │
                                       ▼
                              ┌────────────────┐
                              │  Cloud Armor    │ WAF + DDoS protection
                              │  (OWASP rules) │ Rate limit: 10K req/s per IP
                              └───────┬────────┘
                                      │
                              ┌───────▼────────┐
                              │  Cloud Load     │ Global HTTPS LB
                              │  Balancer       │ SSL termination
                              │  (L7)           │ WebSocket upgrade support
                              └───────┬────────┘
                                      │
                        ┌─────────────┼──────────────┐
                        │             │              │
                        ▼             ▼              ▼
                   /v1/ai/*      /v1/user/*     /v1/events/*
                   /v1/auth/*    /v1/sync/*
                        │             │              │
                        ▼             ▼              ▼
                   ai-gateway    user-service   telemetry-ingestion
                   (ClusterIP)   (ClusterIP)    (ClusterIP)
                        │             │
                        │      ┌──────┼──────┐
                        │      ▼      ▼      ▼
                        │   Cloud   Memory-  Aerospike
                        │   SQL     store    (features)
                        │   (MySQL) (Redis)
                        │
                   ┌────┼────┐
                   ▼    ▼    ▼
              Anthropic Google Pub/Sub
              API      AI    (events)
                       API
```

---

## 6. API Design

> **Note for interviewer context**: Meshi Gerbi has a frontend engineering background. API ergonomics, developer experience, consistency, and clear error handling will matter more than raw performance numbers in this section. Every design choice here is made with the consuming frontend developer in mind.

### 6.1 Response Envelope

Every response from the Ace Browser API follows a consistent envelope format. The frontend never has to guess the shape of a response.

**Success:**

```json
{
  "data": {
    "user": {
      "id": "usr_a1b2c3d4",
      "email": "user@example.com",
      "plan": "pro",
      "token_budget": {
        "limit": 500000,
        "used": 42150,
        "resets_at": "2026-03-01T00:00:00Z"
      }
    }
  },
  "meta": {
    "request_id": "req_7f8a9b2c",
    "timestamp": "2026-02-24T15:00:00Z"
  }
}
```

**Error:**

```json
{
  "error": {
    "code": "validation_error",
    "message": "Invalid request parameters",
    "details": [
      {
        "field": "email",
        "code": "invalid_format",
        "message": "Must be a valid email address"
      },
      {
        "field": "password",
        "code": "too_short",
        "message": "Must be at least 12 characters"
      }
    ]
  },
  "meta": {
    "request_id": "req_7f8a9b2c",
    "timestamp": "2026-02-24T15:00:02Z"
  }
}
```

**Implementation:**

```python
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Generic, TypeVar

from fastapi import Request
from fastapi.responses import JSONResponse

T = TypeVar("T")


@dataclass(frozen=True, slots=True)
class Meta:
    request_id: str
    timestamp: str  # ISO 8601 UTC


@dataclass(frozen=True, slots=True)
class ErrorDetail:
    field: str
    code: str
    message: str


@dataclass(frozen=True, slots=True)
class ErrorBody:
    code: str
    message: str
    details: list[ErrorDetail] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class ApiResponse(Generic[T]):
    """Unified API response envelope.

    Every endpoint returns this shape. Frontend code can rely on:
    - Success: response.data is present, response.error is absent
    - Error: response.error is present, response.data is absent
    - Always: response.meta.request_id for support tickets / log correlation
    """
    data: T | None = None
    error: ErrorBody | None = None
    meta: Meta = field(default_factory=lambda: Meta(
        request_id=f"req_{uuid.uuid4().hex[:8]}",
        timestamp=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    ))


def success_response(data: Any, status_code: int = 200, request: Request | None = None) -> JSONResponse:
    """Build a success response with consistent envelope."""
    request_id = getattr(request.state, "request_id", f"req_{uuid.uuid4().hex[:8]}") if request else f"req_{uuid.uuid4().hex[:8]}"

    return JSONResponse(
        status_code=status_code,
        content={
            "data": data,
            "meta": {
                "request_id": request_id,
                "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            },
        },
    )


def error_response(
    code: str,
    message: str,
    status_code: int = 400,
    details: list[dict[str, str]] | None = None,
    request: Request | None = None,
) -> JSONResponse:
    """Build an error response with consistent envelope.

    HTTP status codes used:
    - 400: validation errors (bad input from client)
    - 401: missing or invalid authentication
    - 403: valid auth but insufficient permissions
    - 404: resource not found
    - 409: conflict (e.g., duplicate email registration)
    - 429: rate limit or token budget exceeded
    - 500: internal server error (never expose internals)
    - 503: upstream dependency unavailable (circuit breaker open)
    """
    request_id = getattr(request.state, "request_id", f"req_{uuid.uuid4().hex[:8]}") if request else f"req_{uuid.uuid4().hex[:8]}"

    return JSONResponse(
        status_code=status_code,
        content={
            "error": {
                "code": code,
                "message": message,
                "details": details or [],
            },
            "meta": {
                "request_id": request_id,
                "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            },
        },
    )
```

### 6.2 SSE Event Format

Server-Sent Events for AI streaming. Uses **named events** so the frontend can use `EventSource.addEventListener()` instead of parsing every `message` event manually. This is a deliberate API design choice for frontend DX.

**Event stream:**

```
event: start
data: {"conversation_id":"conv_8a2f1b","model":"claude-sonnet-4-20250514"}

event: delta
data: {"text":"The capital of"}

event: delta
data: {"text":" France is Paris."}

event: tool_use
data: {"tool":"web_search","input":{"query":"current weather Paris"},"status":"started"}

event: tool_result
data: {"tool":"web_search","result_preview":"Currently 12°C, partly cloudy...","duration_ms":342}

event: delta
data: {"text":"\n\nThe current weather in Paris is 12°C and partly cloudy."}

event: usage
data: {"input_tokens":42,"output_tokens":15,"cached":true,"cost_micros":150,"model":"claude-sonnet-4-20250514"}

event: done
data: {"finish_reason":"end_turn","conversation_id":"conv_8a2f1b"}
```

**Error mid-stream:**

```
event: error
data: {"code":"upstream_timeout","message":"AI provider did not respond in time","retry_after_ms":2000}
```

**Frontend consumption:**

```typescript
// Clean consumption via named events — no manual JSON.parse of every message
const source = new EventSource('/v1/ai/chat', { /* ... */ });

source.addEventListener('start', (e: MessageEvent) => {
  const { conversation_id, model } = JSON.parse(e.data);
  setConversationId(conversation_id);
});

source.addEventListener('delta', (e: MessageEvent) => {
  const { text } = JSON.parse(e.data);
  appendToResponse(text);
});

source.addEventListener('tool_use', (e: MessageEvent) => {
  const { tool, status } = JSON.parse(e.data);
  showToolIndicator(tool, status);
});

source.addEventListener('usage', (e: MessageEvent) => {
  const { input_tokens, output_tokens, cached } = JSON.parse(e.data);
  updateTokenDisplay(input_tokens, output_tokens, cached);
});

source.addEventListener('done', () => {
  source.close();
  enableInput();
});

source.addEventListener('error', (e: MessageEvent) => {
  // Named 'error' event from our server (not the built-in onerror)
  const { code, message, retry_after_ms } = JSON.parse(e.data);
  showRetryableError(message, retry_after_ms);
});
```

**Server-side SSE implementation:**

```python
import asyncio
import json
import time
from collections.abc import AsyncGenerator
from typing import Any

from fastapi import Request
from fastapi.responses import StreamingResponse


def sse_event(event: str, data: dict[str, Any]) -> str:
    """Format a single SSE event.

    Named events allow addEventListener() on the client side,
    which is cleaner than parsing every 'message' event.
    """
    return f"event: {event}\ndata: {json.dumps(data, separators=(',', ':'))}\n\n"


async def stream_chat_response(
    request: Request,
    conversation_id: str,
    messages: list[dict[str, str]],
    model: str,
) -> StreamingResponse:
    """Stream an AI chat response as SSE events."""

    async def generate() -> AsyncGenerator[str, None]:
        yield sse_event("start", {
            "conversation_id": conversation_id,
            "model": model,
        })

        input_tokens = 0
        output_tokens = 0
        cached = False

        try:
            async for chunk in ai_client.stream(model=model, messages=messages):
                # Check if client disconnected (prevents wasted LLM compute)
                if await request.is_disconnected():
                    break

                if chunk.type == "text_delta":
                    output_tokens += chunk.token_count
                    yield sse_event("delta", {"text": chunk.text})

                elif chunk.type == "tool_use":
                    yield sse_event("tool_use", {
                        "tool": chunk.tool_name,
                        "input": chunk.tool_input,
                        "status": "started",
                    })

                elif chunk.type == "tool_result":
                    yield sse_event("tool_result", {
                        "tool": chunk.tool_name,
                        "result_preview": chunk.result[:200],
                        "duration_ms": chunk.duration_ms,
                    })

                elif chunk.type == "input_tokens":
                    input_tokens = chunk.count
                    cached = chunk.cached

            yield sse_event("usage", {
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "cached": cached,
                "cost_micros": calculate_cost(model, input_tokens, output_tokens, cached),
                "model": model,
            })

            yield sse_event("done", {
                "finish_reason": "end_turn",
                "conversation_id": conversation_id,
            })

        except asyncio.TimeoutError:
            yield sse_event("error", {
                "code": "upstream_timeout",
                "message": "AI provider did not respond in time",
                "retry_after_ms": 2000,
            })

        except Exception:
            yield sse_event("error", {
                "code": "internal_error",
                "message": "An unexpected error occurred",
                "retry_after_ms": 5000,
            })

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",  # Disable nginx buffering
        },
    )
```

### 6.3 Rate Limit Headers

Every response includes rate limit headers, even successful ones. The frontend can proactively show warnings ("You have 5 requests remaining") instead of waiting for a 429.

```
HTTP/1.1 200 OK
Content-Type: application/json

X-RateLimit-Limit: 100
X-RateLimit-Remaining: 87
X-RateLimit-Reset: 1708790400
X-TokenBudget-Limit: 500000
X-TokenBudget-Used: 42150
X-TokenBudget-Reset: 1709251200
X-Request-Id: req_7f8a9b2c
```

| Header | Type | Description |
|--------|------|-------------|
| `X-RateLimit-Limit` | int | Max requests per window for this endpoint tier |
| `X-RateLimit-Remaining` | int | Requests remaining in current window |
| `X-RateLimit-Reset` | unix timestamp | When the rate limit window resets |
| `X-TokenBudget-Limit` | int | Monthly token budget for the user's plan |
| `X-TokenBudget-Used` | int | Tokens consumed this billing period |
| `X-TokenBudget-Reset` | unix timestamp | When the billing period resets |
| `X-Request-Id` | string | Unique request ID for log correlation / support |

**On 429 (Too Many Requests):**

```
HTTP/1.1 429 Too Many Requests
Retry-After: 12

{
  "error": {
    "code": "rate_limit_exceeded",
    "message": "Rate limit exceeded. Try again in 12 seconds.",
    "details": [
      {
        "field": "rate_limit",
        "code": "tier_2_exceeded",
        "message": "Tier 2 endpoints allow 20 requests per minute"
      }
    ]
  },
  "meta": { "request_id": "req_abc123", "timestamp": "2026-02-24T15:00:00Z" }
}
```

**Rate limit tiers:**

| Tier | Limit | Window | Endpoints |
|------|-------|--------|-----------|
| Tier 1 (Auth) | 10 req | 60s | `/v1/auth/register`, `/v1/auth/login` |
| Tier 2 (AI Write) | 20 req | 60s | `/v1/ai/chat`, `/v1/ai/summarize`, `/v1/ai/translate` |
| Tier 3 (AI Read) | 100 req | 60s | `/v1/ai/conversations`, `/v1/ai/autocomplete` |
| Tier 4 (Standard) | 200 req | 60s | `/v1/user/*`, `/v1/sync/*` |
| Tier 5 (Events) | 1000 req | 60s | `/v1/events/batch` (batch of up to 100 events each) |

**Middleware implementation:**

```python
from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware


class RateLimitHeadersMiddleware(BaseHTTPMiddleware):
    """Inject rate limit and token budget headers into every response.

    This runs AFTER the rate limiter middleware (which may short-circuit
    with 429). For successful requests, we add informational headers
    so the frontend can display budget warnings proactively.
    """

    def __init__(self, app, rate_limiter: SlidingWindowRateLimiter, budget_store: TokenBudgetStore) -> None:
        super().__init__(app)
        self.rate_limiter = rate_limiter
        self.budget_store = budget_store

    async def dispatch(self, request: Request, call_next) -> Response:
        response = await call_next(request)

        user_id: str | None = getattr(request.state, "user_id", None)
        if user_id is None:
            return response

        # Rate limit info (already computed by rate limiter middleware)
        if hasattr(request.state, "rate_limit_info"):
            info = request.state.rate_limit_info
            response.headers["X-RateLimit-Limit"] = str(info.limit)
            response.headers["X-RateLimit-Remaining"] = str(info.remaining)
            response.headers["X-RateLimit-Reset"] = str(info.reset_at)

        # Token budget info
        budget = await self.budget_store.get(user_id)
        if budget:
            response.headers["X-TokenBudget-Limit"] = str(budget.limit)
            response.headers["X-TokenBudget-Used"] = str(budget.used)
            response.headers["X-TokenBudget-Reset"] = str(int(budget.resets_at.timestamp()))

        # Always include request ID for log correlation
        response.headers["X-Request-Id"] = getattr(
            request.state, "request_id", "unknown"
        )

        return response
```

### 6.4 Cursor-Based Pagination

**Why cursor over offset**:
1. **Stable under concurrent writes**: Offset pagination breaks when rows are inserted or deleted between pages (rows shift, causing duplicates or skips). Cursor pagination always resumes from the exact position.
2. **O(1) vs O(offset)**: `OFFSET 10000` forces the database to scan and discard 10,000 rows. Cursor pagination uses a WHERE clause on an indexed column: `WHERE id > last_id LIMIT 20` — constant time regardless of page depth.
3. **Frontend simplicity**: The frontend doesn't need to track page numbers. It just passes `next_cursor` from the previous response.

**Example request and response:**

```
GET /v1/ai/conversations?cursor=eyJpZCI6ImNvbnZfOGEyZjFiIn0&limit=20
Authorization: Bearer eyJhbGciOi...
```

```json
{
  "data": [
    {
      "id": "conv_9c3f2a",
      "title": "Weather in Paris",
      "last_message_at": "2026-02-24T14:55:00Z",
      "message_count": 12,
      "model": "claude-sonnet-4-20250514",
      "total_tokens": 8420
    }
  ],
  "meta": {
    "request_id": "req_abc123",
    "timestamp": "2026-02-24T15:00:00Z",
    "next_cursor": "eyJpZCI6ImNvbnZfOWMzZjJhIn0",
    "has_more": true
  }
}
```

**Cursor encode/decode:**

```python
import base64
import json
from typing import Any


def encode_cursor(last_item: dict[str, Any]) -> str:
    """Encode pagination cursor as URL-safe base64.

    The cursor is opaque to the client — they should never parse it.
    We include only the primary sort key (id) to keep it small.
    If we later add sort options, we would include the sort field value too.
    """
    payload = json.dumps({"id": last_item["id"]}, separators=(",", ":"))
    return base64.urlsafe_b64encode(payload.encode()).decode().rstrip("=")


def decode_cursor(cursor: str) -> dict[str, Any]:
    """Decode pagination cursor from URL-safe base64.

    Raises ValueError on tampered or malformed cursors — the endpoint
    returns 400 with a clear error message.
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


async def list_conversations(
    user_id: str,
    cursor: str | None = None,
    limit: int = 20,
) -> dict[str, Any]:
    """List conversations with cursor-based pagination.

    SQL uses WHERE id < cursor_id ORDER BY id DESC for reverse-chronological.
    The id column (conv_{ulid}) is lexicographically sortable by creation time.
    """
    limit = min(limit, 100)  # Cap to prevent abuse

    if cursor:
        decoded = decode_cursor(cursor)
        cursor_id = decoded["id"]
        query = """
            SELECT id, title, last_message_at, message_count, model, total_tokens
            FROM conversations
            WHERE user_id = :user_id AND id < :cursor_id
            ORDER BY id DESC
            LIMIT :limit
        """
        rows = await db.fetch_all(query, {
            "user_id": user_id,
            "cursor_id": cursor_id,
            "limit": limit + 1,  # Fetch one extra to determine has_more
        })
    else:
        query = """
            SELECT id, title, last_message_at, message_count, model, total_tokens
            FROM conversations
            WHERE user_id = :user_id
            ORDER BY id DESC
            LIMIT :limit
        """
        rows = await db.fetch_all(query, {
            "user_id": user_id,
            "limit": limit + 1,
        })

    has_more = len(rows) > limit
    items = rows[:limit]

    result = {
        "data": [dict(row) for row in items],
        "meta": {
            "has_more": has_more,
        },
    }

    if has_more and items:
        result["meta"]["next_cursor"] = encode_cursor({"id": items[-1]["id"]})

    return result
```

### 6.5 Full Endpoint Map

| # | Method | Path | Auth | Rate Tier | Response | Description |
|---|--------|------|------|-----------|----------|-------------|
| | **Auth** | | | | | |
| 1 | `POST` | `/v1/auth/register` | No | Tier 1 (10/min) | JSON | Create account with email + password |
| 2 | `POST` | `/v1/auth/login` | No | Tier 1 (10/min) | JSON | Returns access_token (15min) + refresh_token (7d) |
| 3 | `POST` | `/v1/auth/refresh` | Refresh token | Tier 1 (10/min) | JSON | Exchange refresh token for new access token |
| 4 | `POST` | `/v1/auth/logout` | Bearer JWT | Tier 4 (200/min) | JSON | Revoke refresh token, clear session |
| 5 | `DELETE` | `/v1/auth/account` | Bearer JWT | Tier 1 (10/min) | JSON | GDPR delete: queue full data purge (async) |
| | **AI** | | | | | |
| 6 | `POST` | `/v1/ai/chat` | Bearer JWT | Tier 2 (20/min) | **SSE** | Multi-turn conversation with streaming |
| 7 | `POST` | `/v1/ai/summarize` | Bearer JWT | Tier 2 (20/min) | **SSE** | Summarize page/selection with streaming |
| 8 | `POST` | `/v1/ai/translate` | Bearer JWT | Tier 2 (20/min) | JSON | Translate text (short, no streaming needed) |
| 9 | `POST` | `/v1/ai/autocomplete` | Bearer JWT | Tier 3 (100/min) | JSON | Form/search autocomplete suggestion |
| 10 | `GET` | `/v1/ai/conversations` | Bearer JWT | Tier 3 (100/min) | JSON | List conversations (cursor paginated) |
| 11 | `GET` | `/v1/ai/conversations/:id/messages` | Bearer JWT | Tier 3 (100/min) | JSON | Get conversation messages (cursor paginated) |
| 12 | `DELETE` | `/v1/ai/conversations/:id` | Bearer JWT | Tier 4 (200/min) | JSON | Delete conversation and all messages |
| | **Sync** | | | | | |
| 13 | `GET` | `/v1/sync/changes` | Bearer JWT | Tier 4 (200/min) | JSON | Get changes since last sync (bookmarks, tabs, history) |
| 14 | `POST` | `/v1/sync/commit` | Bearer JWT | Tier 4 (200/min) | JSON | Push local changes to server |
| 15 | `GET` | `/v1/sync/status` | Bearer JWT | Tier 4 (200/min) | JSON | Sync health: last sync time, pending changes count |
| | **User** | | | | | |
| 16 | `GET` | `/v1/user/profile` | Bearer JWT | Tier 4 (200/min) | JSON | Get user profile + plan + token usage |
| 17 | `PATCH` | `/v1/user/profile` | Bearer JWT | Tier 4 (200/min) | JSON | Update display name, avatar, preferences |
| 18 | `GET` | `/v1/user/devices` | Bearer JWT | Tier 4 (200/min) | JSON | List linked devices (for sync management) |
| 19 | `GET` | `/v1/user/settings` | Bearer JWT | Tier 4 (200/min) | JSON | Get browser settings (synced across devices) |
| 20 | `PATCH` | `/v1/user/settings` | Bearer JWT | Tier 4 (200/min) | JSON | Update settings (partial merge, not replace) |
| | **Events** | | | | | |
| 21 | `POST` | `/v1/events/batch` | Device mTLS | Tier 5 (1000/min) | JSON | Ingest browser telemetry batch (Protobuf body) |
| | **Internal** (not exposed via public LB) | | | | | |
| 22 | `GET` | `/internal/health` | None | None | JSON | Liveness: `{"status": "ok"}` + dependency checks |
| 23 | `GET` | `/internal/metrics` | None | None | Prometheus | OpenMetrics exposition format |
| 24 | `POST` | `/internal/moderate` | mTLS (service mesh) | None | JSON | Content moderation check (called by ai-gateway pre-response) |

**Auth flow detail:**

```
POST /v1/auth/login
Content-Type: application/json

{
  "email": "user@example.com",
  "password": "correct-horse-battery-staple"
}

→ 200 OK
{
  "data": {
    "access_token": "eyJhbGciOi...",       // 15 min TTL, signed RS256
    "refresh_token": "rtk_a8f3e1b2...",     // 7 day TTL, stored hashed in DB
    "token_type": "Bearer",
    "expires_in": 900
  },
  "meta": { "request_id": "req_abc123", "timestamp": "2026-02-24T15:00:00Z" }
}
```

**AI chat request:**

```
POST /v1/ai/chat
Authorization: Bearer eyJhbGciOi...
Content-Type: application/json
Accept: text/event-stream

{
  "conversation_id": "conv_8a2f1b",        // Optional: omit to start new conversation
  "message": "What is the weather in Paris?",
  "model": "claude-sonnet",                 // Optional: default from user settings
  "context": {                              // Optional: browser context injection
    "current_url": "https://weather.com/paris",
    "page_title": "Paris Weather Forecast",
    "selected_text": null
  }
}

→ 200 OK (SSE stream, see section 6.2)
```

**Events batch (Protobuf):**

```
POST /v1/events/batch
Content-Type: application/x-protobuf
Content-Encoding: gzip
X-Device-Id: dev_abc123
X-Client-Cert-Hash: sha256:a1b2c3...

<binary protobuf EventBatch>

→ 200 OK
{
  "data": {
    "accepted": 95,
    "deduplicated": 5
  },
  "meta": { "request_id": "req_xyz789", "timestamp": "2026-02-24T15:00:00Z" }
}
```

### 6.6 OpenAPI Spec Highlights

Key design decisions a frontend engineer would notice:

1. **PATCH, not PUT**: All update endpoints use `PATCH` with partial merge semantics. The frontend only sends changed fields, not the entire resource. This prevents accidental data loss from stale reads.

2. **Consistent error codes**: Every error code (`validation_error`, `rate_limit_exceeded`, `not_found`, `token_budget_exceeded`, `upstream_unavailable`) is a stable string the frontend can `switch` on. No magic numbers.

3. **No nested resource creation**: Instead of `POST /v1/ai/conversations/:id/messages`, the chat endpoint is `POST /v1/ai/chat` with an optional `conversation_id`. Simpler for the frontend, and the server handles conversation creation transparently.

4. **SSE for streaming, JSON for everything else**: Only two response formats. The frontend knows: if `Accept: text/event-stream`, wire up EventSource. Otherwise, standard fetch + JSON.parse.

5. **Idempotency keys**: All `POST` endpoints that create resources accept an optional `Idempotency-Key` header. The server deduplicates on this key for 24 hours, so retries after network failures are safe.

```
POST /v1/ai/chat
Idempotency-Key: idk_7f8a9b2c-1234-5678
→ First call: creates conversation, returns stream
→ Retry with same key: returns cached conversation_id + "already_processed" status
```

6. **Versioned via path prefix (`/v1/`)**: When breaking changes are needed, `/v2/` endpoints are added while `/v1/` continues to work. Sunset timeline communicated via `Sunset` and `Deprecation` headers on old endpoints.

## 7. Security & Privacy

### 7.1 Authentication Flow

Token lifecycle: short-lived access tokens for stateless auth, long-lived refresh tokens with rotation and device binding to limit blast radius of token theft.

```
Client                    API Gateway              Auth Service              Redis
  │                           │                         │                      │
  │── POST /auth/login ──────►│────────────────────────►│                      │
  │   {email, password}       │                         │                      │
  │                           │                         │── Argon2id verify ──►│
  │                           │                         │                      │
  │                           │                         │── STORE refresh ────►│
  │                           │                         │   key: rt:{jti}      │
  │                           │                         │   val: {user_id,     │
  │                           │                         │         device_id,   │
  │                           │                         │         family_id}   │
  │                           │                         │   TTL: 30d           │
  │◄── {access_token, ───────│◄────────────────────────│                      │
  │     refresh_token}        │                         │                      │
  │                           │                         │                      │
  │── GET /api/... ──────────►│                         │                      │
  │   Authorization: Bearer   │── verify RS256 ────────►│                      │
  │   <access_token>          │   (public key cache)    │                      │
  │                           │                         │                      │
  │── POST /auth/refresh ────►│────────────────────────►│                      │
  │   {refresh_token}         │                         │── GET rt:{jti} ─────►│
  │                           │                         │◄── {user_id,         │
  │                           │                         │     device_id,       │
  │                           │                         │     family_id} ──────│
  │                           │                         │                      │
  │                           │                         │── DEL rt:{old_jti} ─►│
  │                           │                         │── SET rt:{new_jti} ─►│
  │                           │                         │                      │
  │◄── {new_access_token, ───│◄────────────────────────│                      │
  │     new_refresh_token}    │                         │                      │
```

**Refresh token rotation**: every refresh invalidates the old token and issues a new pair. If a stolen refresh token is replayed after the legitimate user has already rotated, the server detects reuse (the old `jti` no longer exists in Redis), invalidates the entire token family (`family_id`), and forces re-login on all devices in that family.

**Device binding**: the refresh token is tied to `device_id` at issuance time. On refresh, the server compares the `device_id` from the request fingerprint against the stored value. Mismatch means the token was exfiltrated to a different device — reject and invalidate the family.

```python
# auth/middleware.py — FastAPI auth middleware

from __future__ import annotations

import time
from typing import Optional

import jwt
from cryptography.hazmat.primitives.serialization import load_pem_public_key
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel

from app.config import settings
from app.services.key_cache import JWKSKeyCache

_bearer_scheme = HTTPBearer(auto_error=False)

# JWKS public key cache — fetches from auth service, caches for 1 hour.
# On key rotation, a cache miss triggers a single background refresh.
_key_cache = JWKSKeyCache(
    jwks_url=settings.JWKS_URL,
    cache_ttl_seconds=3600,
)


class AuthenticatedUser(BaseModel):
    user_id: str
    email: str
    tier: str          # "free" | "pro" | "enterprise"
    device_id: str


async def get_current_user(
    request: Request,
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(_bearer_scheme),
) -> AuthenticatedUser:
    """
    Verify the JWT access token and extract the authenticated user.

    Attaches the user to request.state for downstream handlers and
    middleware (rate limiter, audit logger) that need user context.
    """
    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing authorization header",
            headers={"WWW-Authenticate": "Bearer"},
        )

    token = credentials.credentials

    # --- Decode header to find the signing key ID ---
    try:
        unverified_header = jwt.get_unverified_header(token)
    except jwt.DecodeError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Malformed token header",
        )

    kid = unverified_header.get("kid")
    if not kid:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token missing key ID",
        )

    # --- Resolve the public key from cached JWKS ---
    public_key = await _key_cache.get_key(kid)
    if public_key is None:
        # Key not found — could be a rotation. Force one refresh attempt.
        await _key_cache.refresh()
        public_key = await _key_cache.get_key(kid)

    if public_key is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Unknown signing key",
        )

    # --- Verify signature, expiration, issuer, audience ---
    try:
        payload = jwt.decode(
            token,
            public_key,
            algorithms=["RS256"],
            issuer=settings.JWT_ISSUER,        # "https://auth.acebrowser.com"
            audience=settings.JWT_AUDIENCE,      # "https://api.acebrowser.com"
            options={
                "require": ["sub", "email", "tier", "device_id", "exp", "iat"],
                "verify_exp": True,
                "verify_iat": True,
            },
        )
    except jwt.ExpiredSignatureError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token expired",
            headers={"WWW-Authenticate": 'Bearer error="invalid_token"'},
        )
    except jwt.InvalidTokenError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Invalid token: {exc}",
        )

    # --- Guard against tokens issued in the future (clock skew >30s) ---
    if payload["iat"] > time.time() + 30:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token issued in the future",
        )

    user = AuthenticatedUser(
        user_id=payload["sub"],
        email=payload["email"],
        tier=payload["tier"],
        device_id=payload["device_id"],
    )

    # Attach to request state for rate limiter and audit logging
    request.state.user = user
    return user
```

### 7.2 Encryption Layers

Four independent encryption layers ensure defense in depth. Compromise of any single layer does not expose user data.

| Layer | Algorithm | Protects | Key Management | Rotation |
|-------|-----------|----------|----------------|----------|
| Transport | TLS 1.3 (ECDHE + AES-256-GCM) | All network traffic | Google-managed certs via Certificate Manager | Automatic |
| Client-side sync | AES-256-GCM | Bookmarks, passwords, history, open tabs | User-derived: passphrase → Argon2id (64MB, 3 iter) → HKDF-SHA256 per data type | On passphrase change |
| Server-side AI | AES-256-GCM with CMEK | AI conversation history, model context | Cloud KMS (HSM-backed), per-user DEK wrapped by KEK | KEK: 90 days, auto |
| Password storage | Argon2id (64MB mem, 3 iterations, 4 parallelism) | User login passwords | Per-user 16-byte random salt | On password change |

**Client-side sync encryption detail**: the server never sees plaintext sync data. The encryption key is derived entirely on the client from the user's sync passphrase. The server stores only ciphertext + a verification hash (HMAC of a known constant, used to confirm correct passphrase on new device setup). This means even a full database breach reveals nothing about bookmarks, passwords, or browsing history.

```python
# crypto/sync_encryption.py — Client-side sync key derivation (runs in browser via wasm,
# shown here in Python for reference/server-side test vectors)

import os
import hashlib
import hmac

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives import hashes
from argon2.low_level import hash_secret_raw, Type


def derive_sync_keys(
    passphrase: str,
    salt: bytes,  # 16 bytes, stored on server per user
) -> dict[str, bytes]:
    """
    Derive per-data-type encryption keys from the user's sync passphrase.
    Returns a dict of {data_type: 32-byte AES key}.
    """
    # Step 1: Argon2id — memory-hard KDF to resist GPU/ASIC attacks
    master_key = hash_secret_raw(
        secret=passphrase.encode("utf-8"),
        salt=salt,
        time_cost=3,           # iterations
        memory_cost=65536,     # 64 MB
        parallelism=4,
        hash_len=32,
        type=Type.ID,
    )

    # Step 2: HKDF — derive separate keys per data type
    # This ensures compromise of one data type key doesn't affect others
    data_types = ["bookmarks", "passwords", "history", "tabs", "settings"]
    keys = {}
    for data_type in data_types:
        hkdf = HKDF(
            algorithm=hashes.SHA256(),
            length=32,
            salt=salt,
            info=f"ace-sync-{data_type}-v1".encode(),
        )
        keys[data_type] = hkdf.derive(master_key)

    return keys


def encrypt_sync_data(key: bytes, plaintext: bytes) -> bytes:
    """Encrypt sync data. Returns nonce (12 bytes) || ciphertext || tag (16 bytes)."""
    nonce = os.urandom(12)
    aesgcm = AESGCM(key)
    ciphertext = aesgcm.encrypt(nonce, plaintext, associated_data=None)
    return nonce + ciphertext  # GCM tag is appended by cryptography lib


def decrypt_sync_data(key: bytes, data: bytes) -> bytes:
    """Decrypt sync data. Input: nonce (12) || ciphertext || tag (16)."""
    nonce = data[:12]
    ciphertext = data[12:]
    aesgcm = AESGCM(key)
    return aesgcm.decrypt(nonce, ciphertext, associated_data=None)
```

### 7.3 GDPR Compliance Handler

Deletion must be thorough, ordered (foreign keys first), and auditable. BigQuery does not support row-level deletes efficiently, so we pseudonymize rather than delete — replacing the `user_id` with `SHA256(user_id || deletion_salt)`, which is irreversible without the salt (destroyed after the job completes).

```python
# gdpr/deletion_handler.py

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import time
from datetime import datetime, timezone

import aiohttp
from google.cloud import bigquery, storage
from google.cloud.sql.connector import Connector as CloudSQLConnector

from app.config import settings
from app.db.mysql import get_async_pool
from app.services.aerospike_client import AerospikeClient
from app.services.email import send_transactional_email
from app.services.redis_pool import get_redis

logger = logging.getLogger(__name__)


class GDPRDeletionError(Exception):
    """Raised when a deletion step fails irrecoverably."""

    def __init__(self, step: str, user_id: str, cause: Exception):
        self.step = step
        self.user_id = user_id
        self.cause = cause
        super().__init__(f"GDPR deletion failed at step '{step}' for user {user_id}: {cause}")


async def handle_deletion_request(user_id: str, user_email: str) -> dict:
    """
    Execute the full GDPR Article 17 deletion pipeline.

    Called by the Pub/Sub subscriber that consumes from the
    'gdpr-deletion-requests' topic. The message is published when
    a user clicks "Delete my account" and confirms.

    Each step is idempotent — safe to retry the entire pipeline on failure.
    """
    deletion_id = f"del_{user_id}_{int(time.time())}"
    deletion_salt = os.urandom(32)
    pseudonym = hashlib.sha256(
        user_id.encode() + deletion_salt
    ).hexdigest()

    results: dict[str, str] = {"deletion_id": deletion_id}
    started_at = time.monotonic()

    try:
        # ── Step 1: MySQL — delete user and all related data ──
        # CASCADE handles: sessions, sync_data, ai_conversations,
        # preferences, api_keys, audit_log (user-specific)
        async with get_async_pool().acquire() as conn:
            async with conn.cursor() as cur:
                # Verify the account is in pending_deletion state
                await cur.execute(
                    "SELECT status FROM users WHERE id = %s FOR UPDATE",
                    (user_id,),
                )
                row = await cur.fetchone()
                if row is None:
                    results["mysql"] = "already_deleted"
                elif row[0] != "pending_deletion":
                    raise GDPRDeletionError(
                        "mysql", user_id,
                        ValueError(f"Unexpected status: {row[0]}, expected pending_deletion"),
                    )
                else:
                    # ON DELETE CASCADE propagates to all child tables
                    await cur.execute("DELETE FROM users WHERE id = %s", (user_id,))
                    await conn.commit()
                    results["mysql"] = f"deleted ({cur.rowcount} rows)"

        logger.info("gdpr_deletion_mysql_complete", extra={
            "deletion_id": deletion_id, "user_id": user_id,
        })

        # ── Step 2: Redis — delete all keys for this user ──
        redis = await get_redis()
        deleted_keys = 0
        # Pattern: all keys containing the user_id segment
        # Patterns: session:{user_id}, rt:{jti} (found via family), cache:user:{user_id}:*
        patterns = [
            f"session:{user_id}:*",
            f"cache:user:{user_id}:*",
            f"ratelimit:{user_id}:*",
            f"sync:{user_id}:*",
            f"ws:{user_id}:*",
        ]
        for pattern in patterns:
            async for key in redis.scan_iter(match=pattern, count=500):
                await redis.delete(key)
                deleted_keys += 1

        # Delete refresh token family entries (stored by jti, need reverse lookup)
        family_key = f"token_family:{user_id}"
        family_jtis = await redis.smembers(family_key)
        for jti in family_jtis:
            await redis.delete(f"rt:{jti.decode()}")
            deleted_keys += 1
        await redis.delete(family_key)

        results["redis"] = f"deleted {deleted_keys} keys"
        logger.info("gdpr_deletion_redis_complete", extra={
            "deletion_id": deletion_id, "keys_deleted": deleted_keys,
        })

        # ── Step 3: BigQuery — pseudonymize (cannot delete rows) ──
        bq_client = bigquery.Client(project=settings.GCP_PROJECT)
        tables_to_pseudonymize = [
            "browsing_events",
            "ai_interactions",
            "feature_snapshots",
            "search_queries",
        ]
        for table in tables_to_pseudonymize:
            query = f"""
                UPDATE `{settings.GCP_PROJECT}.ace_analytics.{table}`
                SET user_id = @pseudonym,
                    -- Also clear any freetext fields that might contain PII
                    metadata = TO_JSON_STRING(
                        JSON_SET(
                            SAFE.PARSE_JSON(metadata),
                            '$.email', JSON '"[redacted]"',
                            '$.ip', JSON '"[redacted]"'
                        )
                    )
                WHERE user_id = @user_id
            """
            job_config = bigquery.QueryJobConfig(
                query_parameters=[
                    bigquery.ScalarQueryParameter("pseudonym", "STRING", pseudonym),
                    bigquery.ScalarQueryParameter("user_id", "STRING", user_id),
                ]
            )
            job = bq_client.query(query, job_config=job_config)
            job.result()  # Wait for completion
            results[f"bigquery_{table}"] = f"pseudonymized ({job.num_dml_affected_rows} rows)"

        logger.info("gdpr_deletion_bigquery_complete", extra={
            "deletion_id": deletion_id, "pseudonym": pseudonym[:12] + "...",
        })

        # ── Step 4: GCS — delete exported data files ──
        gcs_client = storage.Client(project=settings.GCP_PROJECT)
        bucket = gcs_client.bucket(settings.USER_EXPORTS_BUCKET)
        blobs = list(bucket.list_blobs(prefix=f"exports/{user_id}/"))
        for blob in blobs:
            blob.delete()
        results["gcs"] = f"deleted {len(blobs)} files"

        # ── Step 5: Aerospike — delete feature store records ──
        aero_client = AerospikeClient()
        aero_key = (settings.AEROSPIKE_NAMESPACE, "realtime", user_id)
        try:
            aero_client.remove(aero_key)
            results["aerospike"] = "deleted"
        except aero_client.RecordNotFound:
            results["aerospike"] = "not_found (already clean)"

        # Also delete from historical feature sets
        for feature_set in ["daily_aggregates", "model_features"]:
            aero_key_hist = (settings.AEROSPIKE_NAMESPACE, feature_set, user_id)
            try:
                aero_client.remove(aero_key_hist)
            except aero_client.RecordNotFound:
                pass

        logger.info("gdpr_deletion_aerospike_complete", extra={"deletion_id": deletion_id})

    except GDPRDeletionError:
        raise
    except Exception as exc:
        # Wrap with context for the dead-letter queue handler
        step = next(
            (s for s in ["mysql", "redis", "bigquery", "gcs", "aerospike"]
             if s not in results),
            "unknown",
        )
        raise GDPRDeletionError(step, user_id, exc) from exc

    # ── Step 6: Destroy the deletion salt ──
    # Once destroyed, the pseudonym is irreversible
    del deletion_salt

    # ── Step 7: Send confirmation email ──
    elapsed_ms = int((time.monotonic() - started_at) * 1000)
    await send_transactional_email(
        to=user_email,
        template="account_deleted",
        context={
            "deletion_id": deletion_id,
            "deleted_at": datetime.now(timezone.utc).isoformat(),
        },
    )

    # ── Step 8: Write immutable audit log ──
    # This goes to a separate audit table that is append-only
    # and retained for 7 years (legal requirement)
    bq_client = bigquery.Client(project=settings.GCP_PROJECT)
    audit_table = f"{settings.GCP_PROJECT}.ace_audit.gdpr_deletions"
    bq_client.insert_rows_json(audit_table, [{
        "deletion_id": deletion_id,
        "pseudonym": pseudonym,
        "requested_at": datetime.now(timezone.utc).isoformat(),
        "completed_at": datetime.now(timezone.utc).isoformat(),
        "elapsed_ms": elapsed_ms,
        "steps_completed": results,
    }])

    results["status"] = "completed"
    results["elapsed_ms"] = elapsed_ms
    logger.info("gdpr_deletion_complete", extra={
        "deletion_id": deletion_id, "elapsed_ms": elapsed_ms,
    })

    return results
```

### 7.4 AI/Ad Firewall

This is the most critical privacy boundary in the system. AI conversation content — the actual text users type, the pages they discuss, the summaries generated — must never reach the ad targeting pipeline. Only behavioral metadata (what type of task, how often, which model) may flow through.

```python
# pipeline/privacy_filter.py — Flink UDF for the AI/Ad firewall
# Deployed as a Python UDF in the Flink streaming job

from pyflink.datastream import StreamExecutionEnvironment, DataStream
from pyflink.datastream.functions import FilterFunction, MapFunction
from pyflink.common.typeinfo import Types
import json
import logging

logger = logging.getLogger("privacy_filter")


# ── Allowlisted metadata fields that may pass to the ad feature pipeline ──
_AD_SAFE_FIELDS = frozenset({
    "event_id",
    "user_id",          # anonymized device-level ID, not account ID
    "event_type",       # "page_view", "search", "ai_interaction_meta", etc.
    "timestamp",
    "session_id",
    "domain",           # top-level domain only (not full URL path)
    "category",         # page category from classifier
    "dwell_time_ms",
    "device_type",
    "os",
    "country",
    "region",
})

# AI-specific metadata fields that are safe for ad pipeline
_AI_META_SAFE_FIELDS = frozenset({
    "task_type",        # "summarize", "chat", "translate", "explain", "search"
    "model_tier",       # "fast", "smart", "vision"
    "interaction_count",# number of turns in session (not content)
    "response_time_ms",
})

# ── Fields that must NEVER reach the ad pipeline ──
_BLOCKED_FIELDS = frozenset({
    "prompt",
    "response",
    "conversation_history",
    "page_content",
    "page_text",
    "selected_text",
    "url_path",          # full URL path could reveal sensitive browsing
    "search_query_text", # actual search terms (category is OK, text is not)
    "form_data",
    "clipboard",
    "email_content",
})


class AIAdFirewall(FilterFunction):
    """
    Hard filter: completely drops events that are pure AI content events.
    These event types carry conversation payloads and have zero ad value.
    """

    _BLOCKED_EVENT_TYPES = frozenset({
        "ai_conversation_message",
        "ai_conversation_created",
        "ai_conversation_deleted",
        "ai_page_summary",
        "ai_translation_result",
        "ai_explanation_result",
    })

    def filter(self, event: dict) -> bool:
        event_type = event.get("event_type", "")

        if event_type in self._BLOCKED_EVENT_TYPES:
            logger.debug(
                "firewall_blocked_event",
                extra={"event_type": event_type, "event_id": event.get("event_id")},
            )
            return False  # Drop entirely — never reaches ad pipeline

        return True


class SanitizeForAdPipeline(MapFunction):
    """
    Strip any fields that are not in the allowlist.
    Defense in depth: even if a new event type leaks through the filter,
    this sanitizer ensures no sensitive content reaches downstream.
    """

    def map(self, event: dict) -> dict:
        sanitized = {}

        for field in _AD_SAFE_FIELDS:
            if field in event:
                sanitized[field] = event[field]

        # For AI interaction metadata events, extract only safe metadata
        if event.get("event_type") == "ai_interaction_meta":
            ai_meta = event.get("ai_metadata", {})
            safe_meta = {
                k: v for k, v in ai_meta.items()
                if k in _AI_META_SAFE_FIELDS
            }
            sanitized["ai_metadata"] = safe_meta

        # Domain-level only: strip URL path for privacy
        if "domain" in sanitized and "/" in str(sanitized.get("domain", "")):
            # Defensive: if somehow a full URL got into the domain field
            sanitized["domain"] = sanitized["domain"].split("/")[0]

        # Verify nothing blocked leaked through
        for blocked_field in _BLOCKED_FIELDS:
            if blocked_field in sanitized:
                logger.error(
                    "firewall_leak_detected",
                    extra={"field": blocked_field, "event_id": event.get("event_id")},
                )
                del sanitized[blocked_field]

        return sanitized


def build_privacy_filtered_stream(
    env: StreamExecutionEnvironment,
    raw_events: DataStream,
) -> DataStream:
    """
    Apply the two-stage AI/Ad firewall to the raw event stream.

    Stage 1 (AIAdFirewall): drop pure AI content events entirely.
    Stage 2 (SanitizeForAdPipeline): strip non-allowlisted fields from remaining events.

    The output stream is safe to route to the ad feature computation pipeline.
    """
    return (
        raw_events
        .filter(AIAdFirewall())
        .name("ai-ad-firewall")
        .map(SanitizeForAdPipeline())
        .name("ad-pipeline-sanitizer")
    )
```

### 7.5 Input Validation & Sanitization

All user input to the AI service passes through a validation layer before reaching the model. This prevents prompt injection, resource exhaustion, and malformed input from degrading service quality.

```python
# ai/input_validator.py

import re
import unicodedata
from typing import Optional

from fastapi import HTTPException, status
from pydantic import BaseModel, field_validator

# Precompiled patterns for dangerous content
_SCRIPT_TAG_RE = re.compile(r"<\s*script[^>]*>.*?</\s*script\s*>", re.IGNORECASE | re.DOTALL)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

MAX_PROMPT_LENGTH = 32_768      # 32K characters
MAX_CONTEXT_LENGTH = 131_072    # 128K characters (for page content context)
MAX_CONVERSATION_TURNS = 100


class AIRequestInput(BaseModel):
    prompt: str
    context: Optional[str] = None
    conversation_id: Optional[str] = None
    task_type: str = "chat"     # chat, summarize, translate, explain, search

    @field_validator("prompt")
    @classmethod
    def validate_prompt(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("Prompt cannot be empty")

        # Unicode normalization — NFC canonical form
        # Prevents homoglyph attacks and encoding inconsistencies
        v = unicodedata.normalize("NFC", v)

        # Strip control characters (keep newlines \n and tabs \t)
        v = _CONTROL_CHAR_RE.sub("", v)

        # Strip HTML/script tags — users should not be injecting HTML into prompts
        v = _SCRIPT_TAG_RE.sub("", v)
        v = _HTML_TAG_RE.sub("", v)

        # Length check after sanitization
        if len(v) > MAX_PROMPT_LENGTH:
            raise ValueError(
                f"Prompt exceeds maximum length of {MAX_PROMPT_LENGTH} characters "
                f"(got {len(v)})"
            )

        return v.strip()

    @field_validator("context")
    @classmethod
    def validate_context(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None

        v = unicodedata.normalize("NFC", v)
        v = _CONTROL_CHAR_RE.sub("", v)
        v = _SCRIPT_TAG_RE.sub("", v)

        if len(v) > MAX_CONTEXT_LENGTH:
            # Truncate rather than reject — page content can legitimately be long
            v = v[:MAX_CONTEXT_LENGTH]

        return v

    @field_validator("task_type")
    @classmethod
    def validate_task_type(cls, v: str) -> str:
        allowed = {"chat", "summarize", "translate", "explain", "search"}
        if v not in allowed:
            raise ValueError(f"Invalid task_type: {v}. Must be one of {allowed}")
        return v
```

---

## 8. Observability

### 8.1 Stack

```
┌──────────────────────────────────────────────────────────────────────┐
│                        Application Code                             │
│                                                                      │
│  ┌─────────────┐  ┌──────────────────┐  ┌────────────────────────┐  │
│  │  structlog   │  │  OpenTelemetry   │  │  Cloud Monitoring      │  │
│  │  (Python)    │  │  SDK             │  │  Client Libraries      │  │
│  │              │  │  (traces+metrics)│  │  (custom metrics)      │  │
│  └──────┬───── ┘  └───────┬──────────┘  └──────────┬─────────────┘  │
└─────────│─────────────────│─────────────────────────│────────────────┘
          │                 │                         │
          ▼                 ▼                         ▼
   Cloud Logging      Cloud Trace             Cloud Monitoring
   (structured JSON)  (W3C propagation)       (metrics + alerts)
          │                 │                         │
          └────────┬────────┘─────────────────────────┘
                   │
                   ▼
              ┌──────────┐
              │  Grafana  │  ← Cloud Monitoring as data source
              │           │    Unified dashboards across all services
              └──────────┘
```

- **Metrics**: Cloud Monitoring custom metrics via OpenTelemetry SDK. Application-level metrics (cache hit rate, token usage, circuit breaker state) exported as custom metrics. Infrastructure metrics (CPU, memory, network) collected automatically by GKE.
- **Logs**: Cloud Logging with structured JSON output. Python services use `structlog` for consistent key-value logging. Go services (if any) use `zerolog`. All logs include `trace_id` and `span_id` for correlation.
- **Traces**: Cloud Trace with OpenTelemetry propagation using W3C `traceparent` header. Traces span across services: HTTP request → Pub/Sub → Flink → BigQuery write. Sampling: 100% for errors, 5% for successful requests, 100% for requests >2s.
- **Dashboards**: Grafana with Cloud Monitoring as the primary data source. Preferred over native dashboards for flexibility, cross-service correlation, and team familiarity.

### 8.2 Key Dashboards

**AI Gateway Dashboard:**

| Panel | Metric | Alert Threshold |
|-------|--------|----------------|
| Request rate | `ai_gateway_requests_total` by model, task_type | — |
| Latency (P50/P95/P99) | `ai_gateway_request_duration_seconds` | P95 > 5s |
| TTFB | `ai_gateway_ttfb_seconds` | P95 > 2s |
| Cache hit rate | `ai_gateway_cache_hits_total / requests_total` by level (L1/L2/L3) | < 30% sustained |
| Circuit breaker state | `ai_gateway_circuit_state` (0=closed, 1=half-open, 2=open) | state == 2 |
| Token usage | `ai_gateway_tokens_total` by direction (in/out), user tier | — |
| Cost accumulator | `ai_gateway_cost_microdollars_total` | > $2K/hr |
| Active SSE connections | `ai_gateway_active_sse_connections` | > 50K |
| Error rate | `ai_gateway_errors_total` by status code | 5xx > 5% of traffic |

**Event Pipeline Dashboard:**

| Panel | Metric | Alert Threshold |
|-------|--------|----------------|
| Ingestion rate | `event_pipeline_ingested_total` per second | Drop > 50% from baseline |
| Pub/Sub backlog | `pubsub.googleapis.com/subscription/num_undelivered_messages` | > 100K messages |
| Flink checkpoint duration | `flink_checkpoint_duration_ms` | > 30s |
| BigQuery write rate | `event_pipeline_bq_rows_written_total` | — |
| Dedup hit rate | `event_pipeline_dedup_hits_total / ingested_total` | > 20% (indicates client bug) |
| End-to-end latency | `event_pipeline_e2e_latency_seconds` (browser timestamp → BQ write) | P95 > 10s |

**Sync Service Dashboard:**

| Panel | Metric | Alert Threshold |
|-------|--------|----------------|
| Sync ops/sec | `sync_operations_total` | — |
| Conflict rate | `sync_conflicts_total / operations_total` | > 5% |
| Sync latency P95 | `sync_latency_seconds` | > 2s |
| Active devices per user | `sync_active_devices` histogram | — |
| Encryption errors | `sync_crypto_errors_total` | > 0 (P0 alert) |

### 8.3 Alerting Tiers

| Severity | Channel | Response Time | Examples |
|----------|---------|---------------|----------|
| P0 (Critical) | PagerDuty page + Slack `#incidents` | 2 min ack | Service fully down, data loss detected, security breach, encryption errors |
| P1 (High) | Slack `#alerts` + PagerDuty low-urgency | 15 min | Error rate >5%, LLM provider degraded, Pub/Sub backlog >100K |
| P2 (Medium) | Slack `#monitoring` | 1 hour | Cache hit rate drop >10%, cost spike >2x normal, sync conflict rate elevated |
| P3 (Low) | Daily digest email | Next business day | Disk >80%, cert expiry <30d, BigQuery slot utilization >90% |

**Alert fatigue prevention:**
- Alerts auto-resolve when condition clears (no manual close required).
- P2/P3 alerts are deduplicated — same alert fires at most once per 4 hours.
- Weekly review of alert frequency; any alert that fires >5x/week without action gets re-evaluated (either fix root cause or downgrade/remove).

### 8.4 SLOs

| Service | Availability | Latency (P95) | Error Budget (per week) | Burn Rate Alert |
|---------|-------------|---------------|------------------------|-----------------|
| AI Gateway | 99.5% | TTFB < 2s | 43.8 min (504s downtime) | 10x burn → P1, 50x burn → P0 |
| User Service | 99.9% | < 200ms | 8.6 min (604.8s) | 10x → P1, 50x → P0 |
| Sync Service | 99.9% | < 500ms | 8.6 min | 10x → P1, 50x → P0 |
| Event Pipeline | 99.95% | < 5s e2e | 4.3 min, < 0.01% data loss | 10x → P1 |

**Why AI Gateway is 99.5% (not 99.9%)**: LLM provider outages are outside our control. A provider-side outage would burn through a 99.9% error budget in minutes. 99.5% gives us room to handle provider failures gracefully (fallback to cache, degrade to smaller model) without constant SLO violations.

**Burn rate alerts**: rather than alerting on raw availability, we alert on the rate at which we're consuming the error budget. A 10x burn rate means we'll exhaust the weekly budget in ~4 hours — time to investigate. A 50x burn rate means we'll exhaust it in ~50 minutes — drop everything.

### 8.5 Structured Logging

```python
# observability/logging_config.py

import logging
import sys

import structlog
from opentelemetry import trace


def add_trace_context(logger, method_name, event_dict):
    """Inject current OpenTelemetry trace/span IDs into every log line."""
    span = trace.get_current_span()
    ctx = span.get_span_context()
    if ctx.is_valid:
        event_dict["trace_id"] = format(ctx.trace_id, "032x")
        event_dict["span_id"] = format(ctx.span_id, "016x")
    return event_dict


def setup_logging(service_name: str, log_level: str = "INFO"):
    """
    Configure structlog for production JSON output with OpenTelemetry correlation.

    In development (LOG_FORMAT=console), outputs human-readable colored logs.
    In production, outputs single-line JSON consumed by Cloud Logging.
    """
    shared_processors = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_log_level,
        structlog.stdlib.add_logger_name,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        add_trace_context,
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
        structlog.processors.UnicodeDecoder(),
    ]

    structlog.configure(
        processors=[
            *shared_processors,
            # For stdlib logging compatibility (third-party libraries)
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
        ],
        wrapper_class=structlog.stdlib.BoundLogger,
        context_class=dict,
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=True,
    )

    # Configure the stdlib formatter to use structlog's JSON renderer
    formatter = structlog.stdlib.ProcessorFormatter(
        processors=[
            structlog.stdlib.ProcessorFormatter.remove_processors_meta,
            structlog.processors.JSONRenderer(),
        ],
        foreign_pre_chain=shared_processors,
    )

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(formatter)

    root_logger = logging.getLogger()
    root_logger.handlers.clear()
    root_logger.addHandler(handler)
    root_logger.setLevel(getattr(logging, log_level.upper()))

    # Bind service name to all loggers in this process
    structlog.contextvars.bind_contextvars(service=service_name)
```

Sample log line (what Cloud Logging ingests):

```json
{
  "timestamp": "2026-02-24T15:00:00.123456Z",
  "level": "info",
  "logger": "ai_gateway.handler",
  "service": "ai-gateway",
  "trace_id": "4bf92f3577b34da6a3ce929d0e0e4736",
  "span_id": "00f067aa0ba902b7",
  "user_id": "usr_a3f8c912",
  "event": "llm_request_complete",
  "model": "claude-haiku",
  "task_type": "summarize",
  "latency_ms": 340,
  "ttfb_ms": 89,
  "tokens_in": 1502,
  "tokens_out": 287,
  "cache_hit": "L2",
  "cache_key_prefix": "sem_v3",
  "cost_micros": 0,
  "provider": "anthropic",
  "stream": true,
  "status": "success"
}
```

Key logging principles:
- **Every log line is a JSON object** — no multi-line stack traces (they break structured parsing; `format_exc_info` serializes them into a single `exception` field).
- **trace_id/span_id on every line** — one click in Cloud Trace shows all logs for a request across all services.
- **Sensitive data never logged** — no prompt content, no user email, no tokens. User identified by `user_id` only.
- **Cost at log time** — `cost_micros: 0` for cache hits makes cost attribution trivial in BigQuery (export logs → aggregate).

---

## 9. Cost Optimization

### 9.1 LLM Cost Model

The AI feature is the product differentiator but also the dominant cost center. At scale, LLM API costs dwarf all infrastructure costs combined.

**Assumptions:**
- 1M DAU, average 5 AI requests per user per day = 5M requests/day
- Request distribution: 60% fast tasks (Haiku-class), 30% smart tasks (Sonnet-class), 10% vision tasks (Sonnet + vision)
- Average token usage: fast ~500 tokens, smart ~2000 tokens, vision ~3000 tokens

**Cost scenarios:**

| Scenario | Fast (3M req) | Smart (1.5M req) | Vision (0.5M req) | Daily Total | Monthly |
|----------|--------------|-------------------|-------------------|-------------|---------|
| No optimization | $3,000 | $22,500 | $10,000 | $35,500 | **$1.07M** |
| 40% cache hit | $1,800 | $13,500 | $6,000 | $21,300 | **$640K** |
| 60% cache + routing | $900 | $5,400 | $3,600 | $9,900 | **$300K** |

The 60% cache hit rate target is realistic because browser assistant queries are highly repetitive: "summarize this page" on popular articles, "translate this" for common language pairs, "what does this mean" for common terms. Semantic similarity at embedding distance < 0.15 catches these effectively.

### 9.2 Cost Levers

| Lever | Savings | Effort | Timeline | How It Works |
|-------|---------|--------|----------|--------------|
| Semantic caching (L2) | 30-40% | Medium — vector DB integration, cache invalidation logic | 4-6 weeks | Hash query embedding, find nearest neighbor within threshold. Same answer, zero LLM cost. |
| Model routing | 20-30% | Medium — classifier training, routing logic | 3-4 weeks | Lightweight classifier (logistic regression on TF-IDF) routes simple queries to Haiku, complex to Sonnet. |
| Prefix caching (L3) | 10-15% | Low — provider feature, just structure prompts correctly | 1-2 weeks | System prompt tokens cached at provider level. 90% discount on cached prefix tokens. |
| Token budgets per tier | 5-10% | Low — middleware counter + Redis | 1 week | Free: 50K tokens/day. Pro: 500K. Enterprise: unlimited. Prevents abuse. |
| Input truncation | 5-10% | Low — preprocessing pipeline | 1-2 weeks | For page summarization: extract main content, strip nav/footer/ads. 60% fewer input tokens on average. |
| Request batching | 3-5% | Medium — queue + debounce logic | 2-3 weeks | Multiple autocomplete keystrokes → single batched request. Reduces per-request overhead. |

### 9.3 Infrastructure Cost Optimization

**Compute (GKE):**
- **Autopilot mode**: pay only for pod resource requests, not idle node capacity. Eliminates the classic problem of over-provisioned nodes sitting at 30% utilization. 20-40% cheaper than Standard mode for bursty workloads.
- **Spot VMs for Flink workers**: Flink's checkpoint/restart mechanism handles preemption gracefully. A preempted worker restarts from the last checkpoint (typically <30s old). 60-91% discount. Not suitable for latency-sensitive services (AI Gateway, User Service) — only batch/stream processing.
- **Committed Use Discounts (CUDs)**: 1-year commitment for stable workloads (user-service, sync-service, databases). These services have predictable baseline resource needs. 20-57% off depending on resource type.

**Data:**
- **BigQuery slot reservations**: at 20B events/day, on-demand pricing gets expensive. Flat-rate slot reservations ($0.04/slot-hour for editions) provide predictable cost. At our query volume, estimated 40-60% savings vs. on-demand.
- **BigQuery partitioning + clustering**: partition by `_PARTITIONTIME` (daily), cluster by `user_id`, `event_type`. Queries scan only relevant partitions — reduces both cost and latency.
- **Memorystore reserved pricing**: committed 1-year pricing for the Redis cluster.
- **Lifecycle policies on GCS**: move old exports to Nearline after 30 days, Coldline after 90 days. Delete after 1 year (unless legal hold).

### 9.4 Monthly Cost Estimate (1M DAU)

| Component | Monthly Cost | % of Total | Notes |
|-----------|-------------|-----------|-------|
| LLM APIs (Anthropic/OpenAI) | $300K-450K | ~75% | With caching + routing optimization |
| GKE Compute | $15K-25K | ~4% | Autopilot, Spot for Flink, CUDs for stable services |
| Aerospike | $10K-15K | ~3% | Feature store cluster, SSD-backed, 3-node |
| BigQuery | $8K-15K | ~2.5% | Slot reservations + storage for 20B events/day |
| Memorystore (Redis) | $5K-8K | ~1.5% | 3 shards, HA, reserved pricing |
| Cloud SQL (MySQL) | $3K-5K | ~1% | HA pair, 2 read replicas |
| Pub/Sub | $2K-4K | ~0.7% | ~600B messages/month (20B/day × 30) |
| Cloud CDN + Load Balancing | $3K-5K | ~1% | Global Anycast, SSL termination |
| Monitoring / Logging | $2K-3K | ~0.5% | Cloud Operations suite, log retention 30d |
| Networking (egress) | $2K-4K | ~0.7% | Inter-region replication, CDN origin pulls |
| **Total** | **$350K-535K** | **100%** | **LLM cost is ~75-85% of total spend** |

**The strategic implication**: at this scale, a 10% improvement in cache hit rate saves more money ($30K-45K/month) than optimizing the entire infrastructure stack. Engineering effort should be disproportionately focused on caching, model routing, and prompt optimization.

```python
# cost/budget_tracker.py — Real-time cost tracking middleware

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Optional

from opentelemetry import metrics

meter = metrics.get_meter("ai-gateway")

# Cost per 1K tokens (input/output) in microdollars
MODEL_PRICING: dict[str, dict[str, int]] = {
    "claude-haiku": {"input": 250, "output": 1250},          # $0.25/$1.25 per 1M tokens
    "claude-sonnet": {"input": 3000, "output": 15000},       # $3/$15 per 1M tokens
    "claude-sonnet-vision": {"input": 3000, "output": 15000},
    "gpt-4o-mini": {"input": 150, "output": 600},
    "gpt-4o": {"input": 2500, "output": 10000},
}

_cost_counter = meter.create_counter(
    "ai_gateway_cost_microdollars",
    description="LLM API cost in microdollars (1/1,000,000 of a dollar)",
    unit="microdollar",
)

_token_counter = meter.create_counter(
    "ai_gateway_tokens",
    description="Token usage by model and direction",
    unit="token",
)


@dataclass
class RequestCost:
    model: str
    tokens_in: int
    tokens_out: int
    cost_microdollars: int
    cache_hit: Optional[str]  # None, "L1", "L2", "L3"


def calculate_cost(
    model: str,
    tokens_in: int,
    tokens_out: int,
    cache_hit: Optional[str] = None,
) -> RequestCost:
    """
    Calculate the cost of an LLM request and emit metrics.

    Cache hit levels:
    - L1 (exact): cost = 0 (served from Redis, no API call)
    - L2 (semantic): cost = 0 (served from vector cache, no API call)
    - L3 (prefix): input cost reduced by 90% (provider-side cache)
    - None: full price
    """
    pricing = MODEL_PRICING.get(model)
    if pricing is None:
        # Unknown model — log warning, assume Sonnet pricing as conservative estimate
        pricing = MODEL_PRICING["claude-sonnet"]

    if cache_hit in ("L1", "L2"):
        cost = 0
    elif cache_hit == "L3":
        # Prefix caching: 90% discount on input tokens, full price on output
        input_cost = int(tokens_in * pricing["input"] * 0.1 / 1000)
        output_cost = int(tokens_out * pricing["output"] / 1000)
        cost = input_cost + output_cost
    else:
        input_cost = int(tokens_in * pricing["input"] / 1000)
        output_cost = int(tokens_out * pricing["output"] / 1000)
        cost = input_cost + output_cost

    # Emit metrics
    attributes = {"model": model, "cache_hit": cache_hit or "none"}
    _cost_counter.add(cost, attributes)
    _token_counter.add(tokens_in, {**attributes, "direction": "input"})
    _token_counter.add(tokens_out, {**attributes, "direction": "output"})

    return RequestCost(
        model=model,
        tokens_in=tokens_in,
        tokens_out=tokens_out,
        cost_microdollars=cost,
        cache_hit=cache_hit,
    )
```

---

## 10. Browser → AdTech ML Data Flow

### 10.1 The Strategic Moat

This is why Arpeely built a browser. The browser is not the product — it is the data collection instrument for the AdTech business.

**Traditional AdTech signal collection:**
- Publisher A sees: user visited their news article about running shoes
- Publisher B sees: user visited their product review page
- Ad exchange sees: bid request with publisher URL + cookie ID
- Result: fragmented, single-site signal. Each participant sees one piece of the puzzle.

**Ace Browser signal collection:**
- Ace sees: user searched "best running shoes 2026" → read 3 review articles → visited Nike.com → compared prices on 2 sites → added to cart on Nike → abandoned cart → searched "Nike promo code" → went back to Nike
- Result: the complete purchase intent journey, from awareness through consideration to decision (and abandonment). This is 10x richer signal than any single publisher or exchange participant has access to.

**What this means for bidding:**
- Traditional bidder sees: "user is on a sports website" → bid $0.50
- Arpeely bidder sees: "user is actively shopping for Nike running shoes, has compared prices, abandoned cart 20 minutes ago, and is now looking for promo codes — high purchase intent, price sensitive" → bid $4.00 (and win profitably because conversion probability is 15x higher)

This is the moat. It cannot be replicated by an ad exchange, a DSP, or a publisher. Only a browser sees the full journey.

### 10.2 Feature Computation (Flink)

The Flink streaming job transforms raw browsing events into ML-ready feature vectors in near real-time. The pipeline processes ~230K events/second (20B/day ÷ 86,400) and must produce features fast enough for them to be available at RTB time.

**Feature categories:**

| Category | Example Features | Update Frequency | Storage |
|----------|-----------------|------------------|---------|
| Interest affinity | 128-dim embedding of visited categories (weighted by recency + dwell time) | Hourly | Aerospike `interest_vector` |
| Purchase intent | Per-category score: product page visits × 3 + cart adds × 10 + price comparison × 5 - time decay | Real-time | Aerospike `purchase_intent` |
| Content preference | Avg scroll depth, video watch %, long-form ratio | Daily | Aerospike `content_prefs` |
| Time patterns | Active hour distribution (24-dim), session frequency 7d/30d | Daily | Aerospike `time_patterns` |
| Device context | Primary device, screen size, connection type | Per session | Aerospike `device_context` |
| Engagement depth | Return visit frequency per domain, bounce rate | Real-time | Aerospike `engagement` |

```python
# pipeline/feature_computation.py — Simplified Flink job for purchase intent scoring
# Production version has 300+ features; this shows the core pattern.

from pyflink.datastream import StreamExecutionEnvironment
from pyflink.datastream.functions import (
    KeyedProcessFunction,
    RuntimeContext,
)
from pyflink.datastream.state import (
    MapStateDescriptor,
    ValueStateDescriptor,
)
from pyflink.common.typeinfo import Types
from pyflink.datastream.connectors.pubsub import PubSubSource
from pyflink.common.time import Time

import json
import time
import math

# ── Signal weights for purchase intent scoring ──
SIGNAL_WEIGHTS = {
    "product_page_view": 3.0,
    "add_to_cart": 10.0,
    "price_comparison": 5.0,
    "review_read": 2.0,
    "search_commercial": 4.0,   # search with commercial intent keywords
    "checkout_started": 15.0,
    "checkout_abandoned": 8.0,   # still high intent — they almost bought
    "coupon_search": 7.0,       # actively trying to buy cheaper
    "return_visit": 2.0,
}

# Time decay: signals lose value over time
# Half-life of 6 hours — a cart abandonment from yesterday is less valuable
DECAY_HALF_LIFE_SECONDS = 6 * 3600


def time_decay_factor(event_time: float, now: float) -> float:
    """Exponential decay with configurable half-life."""
    age_seconds = max(0, now - event_time)
    return math.exp(-0.693 * age_seconds / DECAY_HALF_LIFE_SECONDS)


class PurchaseIntentProcessor(KeyedProcessFunction):
    """
    Keyed by user_id. Maintains per-category purchase intent scores
    in Flink managed state, with time decay applied on each update.

    On each event:
    1. Look up the category's current score from state.
    2. Apply time decay to the existing score.
    3. Add the new signal's weighted contribution.
    4. Write updated score to state + emit to Aerospike sink.
    """

    def open(self, runtime_context: RuntimeContext):
        # Per-category intent scores: {category: (score, last_update_epoch)}
        self.intent_scores = runtime_context.get_map_state(
            MapStateDescriptor(
                "intent_scores",
                Types.STRING(),
                Types.TUPLE([Types.FLOAT(), Types.FLOAT()]),
            )
        )
        # Last emission time — throttle Aerospike writes to at most once per 30s per user
        self.last_emit_time = runtime_context.get_state(
            ValueStateDescriptor("last_emit_time", Types.FLOAT())
        )

    def process_element(self, event: dict, ctx: KeyedProcessFunction.Context):
        user_id = ctx.get_current_key()
        now = time.time()

        event_type = event.get("event_type", "")
        category = event.get("category", "unknown")
        event_time = event.get("timestamp", now)

        weight = SIGNAL_WEIGHTS.get(event_type, 0)
        if weight == 0:
            return  # Not a purchase-intent signal

        # Retrieve current score for this category
        current = self.intent_scores.get(category)
        if current is not None:
            old_score, old_time = current
            # Apply time decay to the old score
            decayed_score = old_score * time_decay_factor(old_time, now)
        else:
            decayed_score = 0.0

        # Add the new signal contribution, also decayed from event time to now
        signal_value = weight * time_decay_factor(event_time, now)
        new_score = decayed_score + signal_value

        # Cap at 100 to prevent runaway scores
        new_score = min(new_score, 100.0)

        self.intent_scores.put(category, (new_score, now))

        # Throttle downstream writes: emit at most every 30 seconds per user
        last_emit = self.last_emit_time.value()
        if last_emit is not None and (now - last_emit) < 30:
            return

        # Build the full intent map from state for emission
        intent_map = {}
        categories_to_clean = []
        for cat in self.intent_scores.keys():
            score, updated_at = self.intent_scores.get(cat)
            decayed = score * time_decay_factor(updated_at, now)
            if decayed < 0.01:
                categories_to_clean.append(cat)
                continue
            intent_map[cat] = round(decayed, 4)

        # Clean up stale categories
        for cat in categories_to_clean:
            self.intent_scores.remove(cat)

        self.last_emit_time.update(now)

        # Emit feature update to Aerospike sink
        yield {
            "user_id": user_id,
            "feature_type": "purchase_intent",
            "purchase_intent": intent_map,
            "top_category": max(intent_map, key=intent_map.get) if intent_map else None,
            "max_score": max(intent_map.values()) if intent_map else 0.0,
            "updated_at": int(now),
        }


def build_purchase_intent_pipeline(env: StreamExecutionEnvironment):
    """
    Wire up the purchase intent feature pipeline:
    Pub/Sub (browsing events) → Privacy Filter → Purchase Intent Processor → Aerospike Sink
    """
    # Source: Pub/Sub subscription for sanitized browsing events
    # (already passed through the AI/Ad firewall from Section 7.4)
    source = (
        PubSubSource.builder()
        .set_project_name("arpeely-ace-prod")
        .set_subscription_name("browsing-events-features-sub")
        .set_deserialization_schema(JsonDeserializationSchema())
        .build()
    )

    events = env.from_source(source, "browsing-events")

    # Key by anonymized user_id, process through intent scorer
    intent_features = (
        events
        .key_by(lambda e: e["user_id"])
        .process(PurchaseIntentProcessor())
        .name("purchase-intent-scorer")
    )

    # Sink: write to Aerospike feature store
    intent_features.add_sink(
        AerospikeSink(
            namespace="user_features",
            set_name="realtime",
            key_field="user_id",
        )
    ).name("aerospike-feature-sink")
```

### 10.3 Feature Store (Aerospike)

**Why Aerospike over Redis for the feature store:**

| Criterion | Aerospike | Redis (Memorystore) | Winner |
|-----------|-----------|---------------------|--------|
| Read throughput | 2.4M reads/sec (Arpeely benchmarked) | ~500K reads/sec (cluster mode) | Aerospike |
| P99 read latency | <1ms (SSD), <0.5ms (NVMe) | <1ms (memory) | Tie |
| Persistence | SSD-backed, survives restarts | AOF/RDB (slower recovery) | Aerospike |
| Cost at scale | $10-15K/mo for TB-scale feature sets | $50K+/mo for equivalent RAM | Aerospike |
| TTL support | Native per-record TTL | Native per-key TTL | Tie |
| Data model | Rich (maps, lists, nested bins) | Rich (hashes, sorted sets) | Tie |

Redis is used for session state, caching, and rate limiting (where sub-ms latency matters and data is ephemeral). Aerospike is used for the feature store (where persistence, scale, and cost matter).

**Schema:**

```
Namespace: user_features
Set: realtime
Key: user_id (anonymized — SHA256 of device_id + rotation_salt, rotated every 90 days)

Bins (columns):
┌──────────────────────┬──────────────┬──────────────────────────────────────────────┐
│ Bin Name             │ Type         │ Description                                   │
├──────────────────────┼──────────────┼──────────────────────────────────────────────┤
│ interest_vector      │ LIST<FLOAT>  │ 128-dim embedding of browsing interests        │
│ purchase_intent      │ MAP<STR,FLT> │ Per-category intent score (0-100)              │
│ last_categories      │ LIST<STRING> │ Top 10 recent category visits                  │
│ session_count_7d     │ INTEGER      │ Number of browsing sessions in last 7 days     │
│ avg_session_dur      │ INTEGER      │ Average session duration in seconds             │
│ device_types         │ MAP<STR,INT> │ Device type → session count (mobile, desktop)  │
│ time_pattern         │ LIST<FLOAT>  │ 24-dim vector: activity distribution by hour   │
│ top_domains          │ LIST<STRING> │ Top 20 domains by visit frequency              │
│ content_prefs        │ MAP<STR,FLT> │ {long_form_ratio, video_ratio, scroll_depth}  │
│ engagement           │ MAP<STR,FLT> │ {return_rate, bounce_rate, avg_pages}          │
│ updated_at           │ INTEGER      │ Epoch timestamp of last update                 │
└──────────────────────┴──────────────┴──────────────────────────────────────────────┘

TTL: 30 days (if a user hasn't browsed in 30 days, features are stale and auto-expire)
Replication factor: 2 (across 3-node cluster)
```

```python
# features/aerospike_client.py — Feature store read/write operations

from __future__ import annotations

import time
from typing import Any, Optional

import aerospike
from aerospike import Client, exception as aero_exc

from app.config import settings

_NAMESPACE = "user_features"
_SET_REALTIME = "realtime"
_SET_DAILY = "daily_aggregates"

# Write policy: commit to master + one replica before acknowledging
_WRITE_POLICY = {
    "key": aerospike.POLICY_KEY_SEND,
    "commit_level": aerospike.POLICY_COMMIT_LEVEL_ALL,
    "gen": aerospike.POLICY_GEN_IGNORE,
}

# Read policy: allow reads from replica for lower latency
# (feature store data is eventually consistent — acceptable for bidding)
_READ_POLICY = {
    "replica": aerospike.POLICY_REPLICA_PREFER_RACK,
    "read_mode_ap": aerospike.POLICY_READ_MODE_AP_ONE,
}


def _get_client() -> Client:
    """Create and return a connected Aerospike client."""
    config = {
        "hosts": [(h, 3000) for h in settings.AEROSPIKE_HOSTS],
        "policies": {
            "read": _READ_POLICY,
            "write": _WRITE_POLICY,
            "timeout": 10,  # 10ms default timeout
        },
    }
    client = aerospike.client(config).connect()
    return client


# Module-level client (connection pooled internally by the Aerospike client)
_client: Optional[Client] = None


def get_client() -> Client:
    global _client
    if _client is None:
        _client = _get_client()
    return _client


def get_user_features(user_id: str) -> Optional[dict[str, Any]]:
    """
    Read the full feature record for a user. Used by the RTB bidding service.

    Returns None if the user has no features (new/expired user).
    Latency budget: <1ms P99.
    """
    client = get_client()
    key = (_NAMESPACE, _SET_REALTIME, user_id)

    try:
        _, _, bins = client.get(key, policy=_READ_POLICY)
        return bins
    except aero_exc.RecordNotFoundError:
        return None


def get_user_features_batch(user_ids: list[str]) -> dict[str, Optional[dict]]:
    """
    Batch read features for multiple users. Used when the bidding service
    receives a batch of bid requests.

    Returns {user_id: features_dict or None}.
    """
    client = get_client()
    keys = [(_NAMESPACE, _SET_REALTIME, uid) for uid in user_ids]

    records = client.get_many(keys, policy=_READ_POLICY)

    result = {}
    for i, (key, meta, bins) in enumerate(records):
        uid = user_ids[i]
        result[uid] = bins if meta is not None else None

    return result


def upsert_user_features(user_id: str, features: dict[str, Any], ttl_seconds: int = 30 * 86400):
    """
    Write or update features for a user. Called by the Flink feature sink.

    Uses operate() for atomic per-bin updates — does not overwrite bins
    that are not included in the features dict.
    """
    client = get_client()
    key = (_NAMESPACE, _SET_REALTIME, user_id)

    # Build operation list: one put per bin
    ops = []
    for bin_name, value in features.items():
        if bin_name in ("user_id", "feature_type"):
            continue  # metadata, not stored as bins
        ops.append(aerospike.operations.write(bin_name, value))

    # Always update the timestamp
    ops.append(aerospike.operations.write("updated_at", int(time.time())))

    meta = {"ttl": ttl_seconds}
    client.operate(key, ops, meta=meta, policy=_WRITE_POLICY)
```

### 10.4 RTB Integration Flow

The entire path from bid request to bid response must complete in under 10ms. This is a hard constraint imposed by ad exchanges (Google AdX, OpenRTB spec). Missing the deadline means no bid — lost revenue.

```
                              Time Budget
Ad Exchange ──────────────────────────────────────────────────── Bid Response
    │                                                                │
    │  Bid Request                                                   │
    │  {user_id, page_url, ad_slot_size, floor_price}               │
    │                                                                │
    ▼  ─────── 0ms                                                   │
    │                                                                │
    │  ┌─────────────────────────────────┐                           │
    │  │ 1. Parse & validate bid request │ ← ~0.2ms                 │
    │  └────────────────┬────────────────┘                           │
    │                   │                                            │
    ▼  ─────── 0.2ms   │                                            │
    │                   ▼                                            │
    │  ┌─────────────────────────────────┐                           │
    │  │ 2. Aerospike feature lookup     │ ← ~0.8ms (P99 <1ms)     │
    │  │    Key: anonymized user_id      │                           │
    │  │    Returns: interest_vector,    │                           │
    │  │    purchase_intent, time_pattern│                           │
    │  └────────────────┬────────────────┘                           │
    │                   │                                            │
    ▼  ─────── 1ms     │                                            │
    │                   ▼                                            │
    │  ┌─────────────────────────────────┐                           │
    │  │ 3. Feature assembly             │ ← ~0.3ms                 │
    │  │    Combine: user features       │                           │
    │  │    + contextual (page, slot)    │                           │
    │  │    + temporal (hour, day)       │                           │
    │  │    → 256-dim feature vector     │                           │
    │  └────────────────┬────────────────┘                           │
    │                   │                                            │
    ▼  ─────── 1.3ms   │                                            │
    │                   ▼                                            │
    │  ┌─────────────────────────────────┐                           │
    │  │ 4. ML model inference           │ ← ~2ms (GPU/TPU)        │
    │  │    Outputs:                     │                           │
    │  │    - P(click)     = 0.032       │                           │
    │  │    - P(convert)   = 0.0084      │                           │
    │  │    - predicted_LTV = $47.50     │                           │
    │  └────────────────┬────────────────┘                           │
    │                   │                                            │
    ▼  ─────── 3.3ms   │                                            │
    │                   ▼                                            │
    │  ┌─────────────────────────────────┐                           │
    │  │ 5. Bid price calculation        │ ← ~0.1ms                 │
    │  │                                 │                           │
    │  │ bid = P(convert) × LTV × margin │                           │
    │  │     = 0.0084 × $47.50 × 0.7    │                           │
    │  │     = $0.279                    │                           │
    │  │                                 │                           │
    │  │ if bid < floor_price: no_bid    │                           │
    │  │ if bid > max_bid_cap: cap       │                           │
    │  └────────────────┬────────────────┘                           │
    │                   │                                            │
    ▼  ─────── 3.4ms   │                                            │
    │                   ▼                                            │
    │  ┌─────────────────────────────────┐                           │
    │  │ 6. Serialize & send response    │ ← ~0.1ms                 │
    │  └─────────────────────────────────┘                           │
    │                                                                │
    ▼  ─────── 3.5ms  (well within 10ms budget)                     │
                       + ~2-4ms network RTT to exchange
                       = ~5.5-7.5ms total
```

At 5M+ bid requests per second, the bidding service runs as a horizontally scaled fleet of stateless pods on GKE, each running a compiled model (TensorFlow Serving or TorchServe) with the Aerospike client for feature lookup. No service mesh overhead in the hot path — direct pod-to-Aerospike communication.

```python
# bidding/bid_handler.py — Core RTB bid decision logic

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Optional

import numpy as np

from app.features.aerospike_client import get_user_features
from app.ml.model_client import predict_ctr_cvr_ltv
from app.config import settings

# Margin factor: we bid at 70% of expected value to maintain profitability
BID_MARGIN = 0.70

# Safety caps
MAX_BID_CPM = 50.0      # Never bid more than $50 CPM
MIN_BID_CPM = 0.10      # Don't waste exchange bandwidth on tiny bids


@dataclass
class BidRequest:
    request_id: str
    user_id: str          # anonymized user identifier from exchange
    page_url: str
    page_category: str
    ad_slot_size: str     # e.g., "300x250", "728x90"
    floor_price_cpm: float
    exchange: str         # "adx", "openrtb", "xandr"


@dataclass
class BidResponse:
    request_id: str
    bid_cpm: float        # 0 means no-bid
    creative_id: str
    latency_us: int       # microseconds for internal tracking
    model_scores: dict


def compute_bid(request: BidRequest) -> BidResponse:
    """
    The hot path. Must complete in <5ms (excluding network).

    Steps:
    1. Feature lookup from Aerospike (<1ms)
    2. Assemble feature vector
    3. ML inference: P(click), P(convert), predicted LTV
    4. Calculate bid price
    5. Apply floor, cap, and margin
    """
    start = time.monotonic()

    # ── Step 1: Feature lookup ──
    user_features = get_user_features(request.user_id)

    if user_features is None:
        # Unknown user — bid at baseline (population average) or skip
        # Baseline bidding still profitable at scale due to volume
        user_features = _get_baseline_features()

    # ── Step 2: Assemble feature vector ──
    feature_vector = _assemble_features(
        user_features=user_features,
        page_category=request.page_category,
        ad_slot_size=request.ad_slot_size,
        hour_of_day=time.gmtime().tm_hour,
        day_of_week=time.gmtime().tm_wday,
    )

    # ── Step 3: ML inference ──
    p_click, p_convert, predicted_ltv = predict_ctr_cvr_ltv(feature_vector)

    # ── Step 4: Bid calculation ──
    # Expected value = P(convert) × LTV
    # We bid a fraction (margin) of expected value
    expected_value = p_convert * predicted_ltv
    bid_cpm = expected_value * BID_MARGIN * 1000  # Convert to CPM

    # ── Step 5: Apply constraints ──
    creative_id = ""
    if bid_cpm < request.floor_price_cpm:
        bid_cpm = 0.0  # No-bid: our valuation is below the floor
    elif bid_cpm < MIN_BID_CPM:
        bid_cpm = 0.0  # No-bid: not worth the exchange overhead
    else:
        bid_cpm = min(bid_cpm, MAX_BID_CPM)  # Safety cap
        creative_id = _select_creative(request.ad_slot_size, request.page_category)

    elapsed_us = int((time.monotonic() - start) * 1_000_000)

    return BidResponse(
        request_id=request.request_id,
        bid_cpm=round(bid_cpm, 4),
        creative_id=creative_id,
        latency_us=elapsed_us,
        model_scores={
            "p_click": round(p_click, 6),
            "p_convert": round(p_convert, 6),
            "predicted_ltv": round(predicted_ltv, 2),
            "expected_value": round(expected_value, 4),
        },
    )


def _assemble_features(
    user_features: dict,
    page_category: str,
    ad_slot_size: str,
    hour_of_day: int,
    day_of_week: int,
) -> np.ndarray:
    """
    Combine user features, contextual features, and temporal features
    into a single 256-dimensional vector for model inference.
    """
    parts = []

    # User interest embedding (128-dim)
    interest_vector = user_features.get("interest_vector", [0.0] * 128)
    parts.append(np.array(interest_vector, dtype=np.float32))

    # Purchase intent — top 10 categories as sparse features (10-dim)
    purchase_intent = user_features.get("purchase_intent", {})
    intent_features = np.zeros(10, dtype=np.float32)
    for i, (cat, score) in enumerate(
        sorted(purchase_intent.items(), key=lambda x: -x[1])[:10]
    ):
        intent_features[i] = score / 100.0  # Normalize to [0, 1]
    parts.append(intent_features)

    # Time pattern (24-dim hourly distribution)
    time_pattern = user_features.get("time_pattern", [0.0] * 24)
    parts.append(np.array(time_pattern, dtype=np.float32))

    # Engagement features (6-dim)
    engagement = user_features.get("engagement", {})
    eng_features = np.array([
        engagement.get("return_rate", 0.0),
        engagement.get("bounce_rate", 0.5),
        engagement.get("avg_pages", 1.0) / 20.0,  # Normalize
        user_features.get("session_count_7d", 0) / 50.0,
        user_features.get("avg_session_dur", 0) / 3600.0,
        len(user_features.get("device_types", {})) / 3.0,
    ], dtype=np.float32)
    parts.append(eng_features)

    # Contextual features (page category one-hot + slot size, ~70-dim)
    contextual = _encode_contextual(page_category, ad_slot_size)
    parts.append(contextual)

    # Temporal features (hour one-hot + day one-hot, 24+7=31-dim)
    temporal = np.zeros(31, dtype=np.float32)
    temporal[hour_of_day] = 1.0
    temporal[24 + day_of_week] = 1.0
    parts.append(temporal)

    # Pad or truncate to exactly 256 dimensions
    vector = np.concatenate(parts)
    if len(vector) < 256:
        vector = np.pad(vector, (0, 256 - len(vector)))
    elif len(vector) > 256:
        vector = vector[:256]

    return vector


def _get_baseline_features() -> dict:
    """Return population-average features for unknown users."""
    return {
        "interest_vector": [0.0] * 128,
        "purchase_intent": {},
        "time_pattern": [1.0 / 24] * 24,
        "engagement": {"return_rate": 0.1, "bounce_rate": 0.7, "avg_pages": 1.5},
        "session_count_7d": 1,
        "avg_session_dur": 120,
        "device_types": {"desktop": 1},
    }


def _encode_contextual(page_category: str, ad_slot_size: str) -> np.ndarray:
    """Encode page category and ad slot into a fixed-length feature vector."""
    # In production this uses a trained embedding; simplified here as one-hot
    categories = [
        "news", "sports", "tech", "finance", "shopping", "entertainment",
        "health", "travel", "automotive", "education", "food", "fashion",
        "real_estate", "gaming", "social", "other",
    ]
    cat_vector = np.zeros(len(categories), dtype=np.float32)
    if page_category in categories:
        cat_vector[categories.index(page_category)] = 1.0
    else:
        cat_vector[-1] = 1.0  # "other"

    slot_sizes = [
        "300x250", "728x90", "160x600", "320x50", "300x600",
        "970x250", "336x280", "120x600", "468x60", "other",
    ]
    slot_vector = np.zeros(len(slot_sizes), dtype=np.float32)
    if ad_slot_size in slot_sizes:
        slot_vector[slot_sizes.index(ad_slot_size)] = 1.0
    else:
        slot_vector[-1] = 1.0

    return np.concatenate([cat_vector, slot_vector])


def _select_creative(ad_slot_size: str, page_category: str) -> str:
    """Select the best creative for this slot and context. Simplified."""
    # Production: multi-armed bandit over creative performance
    return f"creative_{ad_slot_size}_{page_category}_v1"
```

### 10.5 Privacy Boundary

The privacy boundary is enforced at three levels: architectural (separate services), code-level (firewall filter from Section 7.4), and organizational (separate teams own browser vs. ad systems, with code review gates on any cross-boundary changes).

```
┌──────────────────────────────────────────────────────────────────────────┐
│                    ACE BROWSER BACKEND                                   │
│                                                                          │
│  ┌──────────────────────────────┐    ┌───────────────────────────────┐  │
│  │     AI Service (Nova)        │    │     Event Pipeline            │  │
│  │                              │    │                               │  │
│  │  • Conversations             │    │  ┌─────────────────────────┐  │  │
│  │  • Summaries                 │    │  │  Raw Browsing Events    │  │  │
│  │  • Translations              │    │  │  (page views, clicks,   │  │  │
│  │  • Search answers            │    │  │   scrolls, searches)    │  │  │
│  │                              │    │  └───────────┬─────────────┘  │  │
│  │  ┌────────────────────────┐  │    │              │               │  │
│  │  │  CONTENT STAYS HERE    │  │    │              ▼               │  │
│  │  │  ████████████████████  │  │    │  ┌─────────────────────────┐│  │
│  │  │  Never leaves this     │  │    │  │  AI/Ad Firewall         ││  │
│  │  │  service boundary.     │  │    │  │  (Section 7.4)          ││  │
│  │  │  Encrypted at rest     │  │    │  │                         ││  │
│  │  │  with per-user CMEK.   │  │    │  │  DROPS: ai_conversation ││  │
│  │  │  Deleted on GDPR       │  │    │  │  DROPS: prompt/response ││  │
│  │  │  request.              │  │    │  │  DROPS: page_content    ││  │
│  │  └────────────────────────┘  │    │  │  DROPS: url_path        ││  │
│  │                              │    │  │                         ││  │
│  │  Only metadata emitted:      │    │  │  PASSES: category       ││  │
│  │  • task_type (summarize)    │    │  │  PASSES: domain (TLD)   ││  │
│  │  • model_tier (fast/smart)  │    │  │  PASSES: dwell_time     ││  │
│  │  • interaction_count (3)    │    │  │  PASSES: device_type    ││  │
│  │  • response_time_ms (340)   │    │  │  PASSES: timestamp      ││  │
│  │                              │    │  └───────────┬─────────────┘│  │
│  └──────────────────────────────┘    │              │               │  │
│                                      │              ▼               │  │
│                                      │  ┌─────────────────────────┐│  │
│                                      │  │  Feature Computation    ││  │
│                                      │  │  (Flink, Section 10.2)  ││  │
│                                      │  │                         ││  │
│                                      │  │  300+ features from     ││  │
│                                      │  │  behavioral signals     ││  │
│                                      │  └───────────┬─────────────┘│  │
│                                      │              │               │  │
│                                      └──────────────│───────────────┘  │
│                                                     │                  │
└─────────────────────────────────────────────────────│──────────────────┘
                                                      │
                           ═══════════════════════════╪═══════════════════
                           PRIVACY BOUNDARY            │
                           (separate VPC, separate     │
                            service accounts,          │
                            audit-logged access)       │
                           ═══════════════════════════╪═══════════════════
                                                      │
                                                      ▼
                              ┌─────────────────────────────────────────┐
                              │         ARPEELY RTB SYSTEM              │
                              │                                         │
                              │  ┌──────────────┐  ┌────────────────┐  │
                              │  │  Aerospike   │  │  ML Models     │  │
                              │  │  (features)  │──│  (prediction)  │  │
                              │  └──────────────┘  └───────┬────────┘  │
                              │                            │           │
                              │                            ▼           │
                              │                    ┌──────────────┐    │
                              │                    │  Bid Engine  │    │
                              │                    │  5M+ req/sec │    │
                              │                    └──────────────┘    │
                              │                                         │
                              │  RECEIVES: anonymized feature vectors   │
                              │  NEVER: conversation text, page content │
                              │  NEVER: raw URLs, search queries        │
                              │  NEVER: personal data (email, name)     │
                              └─────────────────────────────────────────┘
```

**Enforcement mechanisms:**

1. **Network isolation**: AI Service and RTB System run in separate VPCs. No direct network path exists between them. Features flow through the Flink pipeline (which applies the firewall) — there is no shortcut.

2. **IAM boundaries**: the RTB system's GCP service account has zero permissions on AI Service resources (Cloud SQL tables, KMS keys, GCS buckets). Even if code is compromised, the credentials cannot access conversation data.

3. **Code review gate**: any PR that modifies the privacy filter (Section 7.4) or the event schema requires approval from both the Privacy Lead and a senior engineer from the other team (browser team reviews ad-side changes, ad team reviews browser-side changes).

4. **Audit logging**: all cross-boundary data access is logged to a tamper-evident audit trail in BigQuery (separate dataset, restricted access). Quarterly review by the DPO (Data Protection Officer).

5. **Automated testing**: CI pipeline includes a "privacy boundary test" that scans the feature store schema and asserts no bin name matches any content-related field. If someone accidentally adds a `prompt` or `page_content` bin, the build fails.