---
name: ai-gateway
description: >-
  AI service layer (Nova) patterns including SSE streaming, PII anonymization,
  multi-provider model routing, three-tier caching, circuit breakers, token
  budgets, and browsing context injection. Use when working with the ai-gateway
  FastAPI service or LLM integration.
---

# AI Gateway Skill

## Instructions

When users work with the ai-gateway service, LLM integration, or Nova AI features:

1. Reference the architecture document Section 2 for detailed implementations
2. Follow the FastAPI async patterns (asyncio + SSE streaming)
3. Ensure PII anonymization runs BEFORE any LLM provider call
4. Apply circuit breaker fallback chains when integrating new providers
5. Use three-tier caching strategy for all LLM responses

## Service Overview

**Language**: Python 3.12 / FastAPI
**GKE Resources**: 4-16 pods, 2 vCPU / 4 GiB each
**Backing Store**: Memorystore (Redis), LLM provider APIs
**HPA Metric**: `active_sse_connections` (target: 200 per pod)

## SSE Streaming Architecture

Named SSE events for structured client-side handling:

| Event | Payload | Purpose |
|-------|---------|---------|
| `start` | `{conversation_id, model}` | Model selection metadata |
| `delta` | `{text}` | Incremental content tokens |
| `tool_use` | `{tool, input, status}` | Tool invocation started |
| `tool_result` | `{tool, result_preview, duration_ms}` | Tool result summary |
| `usage` | `{input_tokens, output_tokens, cached, cost_micros}` | Token counts |
| `done` | `{finish_reason, conversation_id}` | Stream complete |
| `error` | `{code, message, retry_after_ms}` | Mid-stream error |

```python
# SSE event formatting
def sse_event(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, separators=(',', ':'))}\n\n"
```

**Critical patterns:**
- Check `request.is_disconnected()` during streaming to avoid wasted LLM compute
- Use `X-Accel-Buffering: no` header to disable nginx buffering for SSE
- StreamingResponse with `media_type="text/event-stream"`

## Anonymization Proxy

PII must NEVER leave our infrastructure. The anonymizer sits between user messages and LLM providers.

**Pattern flow:**
```
User message -> Anonymizer.anonymize_messages() -> [PLACEHOLDERS] -> LLM Provider
LLM response -> StreamRehydrator.feed(chunk) -> [ORIGINAL VALUES] -> User
```

**PII patterns** (in order of specificity):
1. Credit cards (Luhn-validated)
2. SSN (XXX-XX-XXXX)
3. Email addresses
4. Phone numbers (international + US)
5. IPv4 / IPv6 addresses

**StreamRehydrator** handles partial placeholders split across stream chunks:
- Buffers trailing `[` without matching `]`
- Reassembles across chunk boundaries (e.g., `[EMA` + `IL_1]`)
- Call `flush()` at end of stream

## Model Routing

Task-specific model selection with fallback chains:

| Task | Model | Provider | Latency Target |
|------|-------|----------|---------------|
| `autocomplete` | Claude 3.5 Haiku | Anthropic | <300ms |
| `summarize` | Claude 3.5 Haiku | Anthropic | <500ms |
| `translate` | Claude 3.5 Haiku | Anthropic | <500ms |
| `chat` | Claude 4 Sonnet | Anthropic | <2s |
| `reasoning` | Claude 4 Sonnet | Anthropic | <5s |
| `analyze_image` | Claude 4 Sonnet | Anthropic | <3s |
| `content_create` | Claude 4 Sonnet | Anthropic | <8s |
| `scam_detect` | Claude 4 Sonnet | Anthropic | <1s |

**Routing rules:**
- Vision model forced if messages contain image content
- Fallback chains: same-tier providers first, then lower tier
- Router is stateless (circuit breaker state handled separately)

## Three-Tier Caching

```
Request -> L1 (Exact) -> L2 (Semantic) -> L3 (Provider) -> LLM
           Redis STRING   Redis VSS    cachePoint blocks
           TTL: 1h        TTL: 24h     90% input discount
           Hit: ~15-20%   Hit: ~10-15% Quality: 100%
```

**L1**: SHA256(model + messages) -> response cache
**L2**: Embedding cosine distance < 0.95 via Redis Vector Search
**L3**: `cachePoint` blocks in system prompt + tool definitions (provider-side)

**Key rules:**
- L1 is authoritative cache
- L2 is best-effort (failures never fail the request)
- System prompt (~2000 tokens) is cached by provider; dynamic browsing context is not

## Circuit Breaker

Per-provider state machine:
```
CLOSED --(5 failures / 60s)--> OPEN
  ^                              |
  |  (probe succeeds)            | (30s cooldown)
  +----------- HALF_OPEN <------+
```

**ProviderCaller** orchestration:
1. Build attempt chain: primary + fallbacks
2. Stream from first non-OPEN provider
3. Record success/failure to update breaker state
4. Raise error only after all providers exhausted

## Token Budget Tracker

| Tier | Daily Request Limit |
|------|-------------------|
| FREE | 50 |
| PRO | 500 |
| ENTERPRISE | unlimited (-1) |

- Redis HASH: `budget:{user_id}` -> `{used, limit, reset_at}`
- Lua script for atomic check-and-increment (prevents TOCTOU)
- FastAPI middleware enforces on AI endpoints only (`/v1/chat/`, `/v1/summarize/`, `/v1/translate/`)
- Returns 429 with `reset_at` timestamp

## Browsing Context Manager

Nova knows what the user is viewing. Redis structures per user:

| Key Pattern | Type | Purpose |
|-------------|------|---------|
| `context:pages:{user_id}` | LIST | Last 50 page visits |
| `context:interests:{user_id}` | ZSET | Interest categories (scored by recency) |
| `context:active:{user_id}` | STRING | Current active tab |

**System prompt assembly:**
- Stable prefix (~2000 tokens): cached by provider via L3
- Dynamic context (~200-500 tokens): per-request, full price
- Full URLs NOT sent to LLM -- only sanitized domains + titles (privacy)

## Debugging

### SSE Stream Not Reaching Client
- Check nginx/CDN buffering is disabled (`X-Accel-Buffering: no`)
- Verify `Cache-Control: no-cache` + `Connection: keep-alive` headers
- Check client disconnect detection (`request.is_disconnected()`)

### Cache Hit Rate Too Low
- Verify L1 key includes model in hash (model switch invalidates cache)
- Check L2 embedding function is producing consistent vectors
- Monitor Redis memory -- eviction policy may be clearing cache keys

### Circuit Breaker Stuck Open
- Check failure window (60s) -- stale failures may have already expired
- Verify cooldown (30s) has elapsed for HALF_OPEN transition
- Check `total_short_circuits` metric for severity

### PII Leaking to Provider
- Verify `anonymize_messages()` runs on ALL user messages
- Check `create_rehydrator()` is used for streaming (not `rehydrate()`)
- Audit Luhn check for credit card false negatives
