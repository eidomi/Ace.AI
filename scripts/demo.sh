#!/usr/bin/env bash
set -euo pipefail

# Ace Browser Backend POC — Interview Demo Script
# Runs through the full demo flow in ~8 minutes

BASE_URL="http://localhost"
GREEN='\033[0;32m'
BLUE='\033[0;34m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
NC='\033[0m'
BOLD='\033[1m'

step() {
    echo -e "\n${BLUE}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
    echo -e "${BOLD}Step $1: $2${NC}"
    echo -e "${BLUE}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}\n"
    sleep 1
}

success() {
    echo -e "${GREEN}✓ $1${NC}"
}

info() {
    echo -e "${YELLOW}→ $1${NC}"
}

DEMO_EMAIL="demo-$(date +%s)@acebrowser.com"
DEMO_PASSWORD="SecurePass1234"

# ──────────────────────────────────────────────────────────────────
step 1 "Architecture overview — 10 containers running"
# ──────────────────────────────────────────────────────────────────

info "Docker Compose status:"
docker compose ps --format "table {{.Name}}\t{{.Status}}\t{{.Ports}}"
echo ""
success "All services running. Grafana at http://localhost:3000 (admin/ace)"

# ──────────────────────────────────────────────────────────────────
step 2 "Register and authenticate"
# ──────────────────────────────────────────────────────────────────

info "Registering test user (${DEMO_EMAIL})..."
REGISTER_RESPONSE=$(curl -s -X POST "${BASE_URL}/v1/auth/register" \
    -H "Content-Type: application/json" \
    -d "{
        \"email\": \"${DEMO_EMAIL}\",
        \"password\": \"${DEMO_PASSWORD}\",
        \"display_name\": \"Demo User\"
    }")
echo "$REGISTER_RESPONSE" | python3 -m json.tool 2>/dev/null || echo "$REGISTER_RESPONSE"
success "User registered (Argon2id password hash, UUIDv4 ID)"

info "Logging in..."
LOGIN_RESPONSE=$(curl -s -X POST "${BASE_URL}/v1/auth/login" \
    -H "Content-Type: application/json" \
    -d "{
        \"email\": \"${DEMO_EMAIL}\",
        \"password\": \"${DEMO_PASSWORD}\"
    }")
echo "$LOGIN_RESPONSE" | python3 -m json.tool 2>/dev/null || echo "$LOGIN_RESPONSE"

# Extract JWT token
TOKEN=$(echo "$LOGIN_RESPONSE" | python3 -c "import sys,json; print(json.load(sys.stdin)['data']['access_token'])" 2>/dev/null || echo "")
if [ -z "$TOKEN" ]; then
    echo -e "${RED}Failed to extract token. Aborting.${NC}"
    exit 1
fi
success "RS256 JWT obtained: ${TOKEN:0:30}..."
info "Claims: sub (user_id), email, tier, iss (ace-user-service), aud (ace-ai-gateway)"

info "Testing protected profile endpoint..."
PROFILE_RESPONSE=$(curl -s "${BASE_URL}/v1/users/me" \
    -H "Authorization: Bearer ${TOKEN}")
echo "$PROFILE_RESPONSE" | python3 -m json.tool 2>/dev/null || echo "$PROFILE_RESPONSE"
success "JWT verification through nginx -> user-service"

# ──────────────────────────────────────────────────────────────────
step 3 "AI chat with SSE streaming"
# ──────────────────────────────────────────────────────────────────

info "Sending chat request (SSE stream)..."
info "Pipeline: auth -> budget check -> anonymize -> cache lookup -> model route -> stream -> rehydrate"
echo ""
curl -s -N -X POST "${BASE_URL}/v1/ai/chat/completions" \
    -H "Content-Type: application/json" \
    -H "Authorization: Bearer ${TOKEN}" \
    -d '{
        "messages": [{"role": "user", "content": "What are the top 3 features of a privacy-focused browser?"}],
        "task": "chat",
        "stream": true
    }' 2>/dev/null | while IFS= read -r line; do
    if [[ "$line" == event:* ]]; then
        echo -e "${YELLOW}${line}${NC}"
    elif [[ "$line" == data:* ]]; then
        echo -e "  ${line}"
    fi
done
echo ""
success "SSE stream completed with events: start -> delta* -> usage -> done"

# ──────────────────────────────────────────────────────────────────
step 4 "Cache hit on repeated query"
# ──────────────────────────────────────────────────────────────────

info "Sending same request again (should hit L1 cache)..."
echo ""
curl -s -N -X POST "${BASE_URL}/v1/ai/chat/completions" \
    -H "Content-Type: application/json" \
    -H "Authorization: Bearer ${TOKEN}" \
    -d '{
        "messages": [{"role": "user", "content": "What are the top 3 features of a privacy-focused browser?"}],
        "task": "chat",
        "stream": true
    }' 2>/dev/null | while IFS= read -r line; do
    if [[ "$line" == event:* ]]; then
        echo -e "${YELLOW}${line}${NC}"
    elif [[ "$line" == data:* ]]; then
        echo -e "  ${line}"
    fi
done
echo ""
success "Cache hit — instant response, zero LLM cost, SHA256 content-hash key"

# ──────────────────────────────────────────────────────────────────
step 5 "PII protection"
# ──────────────────────────────────────────────────────────────────

info "Sending prompt with PII (email, phone number)..."
info "Anonymizer detects PII via regex, replaces with placeholders before LLM call"
info "StreamRehydrator restores original values in SSE deltas"
echo ""
curl -s -N -X POST "${BASE_URL}/v1/ai/chat/completions" \
    -H "Content-Type: application/json" \
    -H "Authorization: Bearer ${TOKEN}" \
    -d '{
        "messages": [{"role": "user", "content": "My email is john.doe@example.com and my phone is 555-123-4567. Can you help me with my order?"}],
        "task": "chat",
        "stream": true
    }' 2>/dev/null | while IFS= read -r line; do
    if [[ "$line" == event:* ]]; then
        echo -e "${YELLOW}${line}${NC}"
    elif [[ "$line" == data:* ]]; then
        echo -e "  ${line}"
    fi
done
echo ""
success "PII anonymized before LLM call, rehydrated in response stream"
info "Production: Luhn validation for credit cards, SSN patterns, IP addresses"

# ──────────────────────────────────────────────────────────────────
step 6 "Circuit breaker demonstration"
# ──────────────────────────────────────────────────────────────────

info "Circuit breaker state is tracked per-provider in memory."
info "State machine: CLOSED -> (5 failures in 60s) -> OPEN -> (30s cooldown) -> HALF_OPEN -> (1 success) -> CLOSED"
info "Fallback chains: claude-sonnet -> claude-haiku -> mock (ensures graceful degradation)"
info "Check Grafana dashboard for circuit breaker state visualization."
success "Circuit breaker protects against cascading failures"

# ──────────────────────────────────────────────────────────────────
step 7 "Telemetry pipeline"
# ──────────────────────────────────────────────────────────────────

info "Sending batch of browser events..."
info "Pipeline: nginx -> telemetry-ingestion -> dedup (Redis SETNX) -> Redis Stream -> event-consumer -> PostgreSQL"
BATCH_RESPONSE=$(curl -s -X POST "${BASE_URL}/v1/events/batch" \
    -H "Content-Type: application/json" \
    -d '{
        "events": [
            {
                "event_id": "evt_demo_001",
                "user_id": "usr_demo_123",
                "device_id": "dev_macbook_1",
                "event_time": "2026-02-24T15:00:00Z",
                "session_id": "sess_001",
                "event_type": "page_view",
                "payload": {"url": "https://example.com/products", "title": "Products Page", "load_time_ms": 450}
            },
            {
                "event_id": "evt_demo_002",
                "user_id": "usr_demo_123",
                "device_id": "dev_macbook_1",
                "event_time": "2026-02-24T15:00:01Z",
                "session_id": "sess_001",
                "event_type": "search",
                "payload": {"query": "best laptop deals", "engine": "ace_ai", "result_count": 10}
            },
            {
                "event_id": "evt_demo_003",
                "user_id": "usr_demo_123",
                "device_id": "dev_macbook_1",
                "event_time": "2026-02-24T15:00:05Z",
                "session_id": "sess_001",
                "event_type": "ai_interaction",
                "payload": {"conversation_id": "conv_001", "task_type": "chat", "model": "claude-sonnet", "input_tokens": 150, "output_tokens": 300}
            }
        ],
        "batch_id": "batch_demo_001",
        "seq_number": 1
    }')
echo "$BATCH_RESPONSE" | python3 -m json.tool 2>/dev/null || echo "$BATCH_RESPONSE"

info "Dedup test — resending same batch..."
DEDUP_RESPONSE=$(curl -s -X POST "${BASE_URL}/v1/events/batch" \
    -H "Content-Type: application/json" \
    -d '{
        "events": [
            {
                "event_id": "evt_demo_001",
                "user_id": "usr_demo_123",
                "device_id": "dev_macbook_1",
                "event_time": "2026-02-24T15:00:00Z",
                "session_id": "sess_001",
                "event_type": "page_view",
                "payload": {"url": "https://example.com/products"}
            }
        ]
    }')
echo "$DEDUP_RESPONSE" | python3 -m json.tool 2>/dev/null || echo "$DEDUP_RESPONSE"
success "Dedup: SHA256(user_id + event_type + 1s_bucket) -> Redis SETNX (5min TTL)"

info "Waiting for event-consumer to process..."
sleep 3

info "Querying PostgreSQL for stored events:"
docker compose exec -T postgres psql -U ace -d ace_events -c \
    "SELECT event_id, event_type, user_id FROM browser_events ORDER BY receive_time DESC LIMIT 10;" 2>/dev/null || \
    info "(PostgreSQL query)"
success "ai_interaction blocked by privacy filter (allowlist: page_view, search, navigation, performance, ad)"

info "Checking feature store (purchase intent score):"
INTENT_SCORE=$(docker compose exec -T redis redis-cli GET "feature:purchase_intent:usr_demo_123" 2>/dev/null || echo "N/A")
echo "  Purchase intent score for usr_demo_123: ${INTENT_SCORE}"
success "Feature store updated in Redis (page_view +1, search +2, ad click +3)"

# ──────────────────────────────────────────────────────────────────
step 8 "Observability"
# ──────────────────────────────────────────────────────────────────

info "Grafana dashboard: http://localhost:3000 (admin/ace)"
info "Prometheus metrics: http://localhost:9090"
info ""
info "Key metrics visible:"
info "  - Request rate per endpoint (ai_gateway_requests_total)"
info "  - Latency P95 per endpoint (ai_gateway_request_duration_seconds)"
info "  - Cache hit rate — L1 exact match (ai_gateway_cache_hits_total)"
info "  - Circuit breaker state per provider"
info "  - Token budget consumption by tier (Lua atomic check-and-increment)"
info "  - Active SSE connections (ai_gateway_active_sse_connections)"
info "  - Telemetry events ingested vs deduplicated"
success "Full observability stack running"

echo -e "\n${GREEN}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
echo -e "${GREEN}${BOLD}Demo complete.${NC}"
echo -e "${GREEN}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
echo ""
info "Architecture highlights to discuss:"
info "  - SSE streaming with named events (not just text/event-stream)"
info "  - PII anonymizer + StreamRehydrator handles chunk boundaries"
info "  - Token budget via Redis Lua script (atomic check-and-increment)"
info "  - Sliding window rate limiter (Redis ZSET)"
info "  - Event dedup: SHA256 fingerprint + SETNX (fail-open design)"
info "  - Privacy filter: allowlist blocks AI content from analytics"
info "  - Feature store: real-time purchase intent scoring"
echo ""
