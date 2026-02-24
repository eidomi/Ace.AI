# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

AI-powered SEO analysis, content generation, and WordPress publishing platform at `seo-agent/`.

**Three pipelines:**
1. **Audit Pipeline** — WordPress site analysis via Step Functions (collect → analyze → report → notify)
2. **Content Pipeline** — Autonomous article generation via Bedrock Converse API + Firecrawl
3. **Publishing Pipeline** — Score → enhance → Elementor publish → Playwright verify (Docker Lambda with Chromium)

**Region**: eu-north-1 | **Requirements**: Python 3.9+, AWS CDK 2.120+

**Deployed API**: `https://api.aiagentssee.com/v1/`

## Commands

### Development Setup
```bash
cd seo-agent
pip install -e ".[dev]"
```

### Testing
```bash
# Unit tests (951 tests, 88% coverage)
cd seo-agent
source .venv/bin/activate
PYTHONPATH=src pytest tests/unit/ -v

# Single test file
pytest tests/unit/test_meta_analyzer.py -v

# Single test
pytest tests/unit/test_meta_analyzer.py::test_optimal_title -v

# With coverage
pytest tests/unit/ --cov=seo_agent --cov-report=html

# Integration tests — moto-based (no credentials needed)
PYTHONPATH=src pytest tests/integration/test_dashboard_integration.py \
  tests/integration/test_wp_publisher_integration.py \
  tests/integration/test_content_agent_integration.py \
  tests/integration/test_storage_integration.py \
  tests/integration/test_seo_validator_on_real_articles.py -v

# Integration tests — live WordPress (requires WP credentials)
WP_TEST_URL=https://ec-exhibits.com WP_TEST_USER=Yehuda \
  WP_TEST_APP_PASSWORD="..." \
  PYTHONPATH=src pytest tests/integration/test_wordpress_publisher_live.py -v -m integration

# Frontend E2E tests
cd frontend && npx playwright test
```

### CDK Deployment
```bash
cd seo-agent/cdk
source ../.venv/bin/activate
PYTHONPATH=../src:. npx cdk synth    # Validate stack
PYTHONPATH=../src:. npx cdk deploy   # Deploy to AWS (eu-north-1)
```

### Frontend (Static)
```bash
cd seo-agent/frontend && python3 -m http.server 8080
```

## Development Guidelines

### General Principles
- Avoid over-engineering. Only make changes that are directly requested or clearly necessary.
- Always use Context7 MCP when library/API documentation is needed — without being explicitly asked.
- Don't modify existing tests unless explicitly instructed. Tests validate production behavior.
- Implement with TDD following red-green-refactor cycle.
- Evidence > Assumptions | Measurements > Estimates. New evidence contradicts → ADJUST immediately.

### Debugging Philosophy
- Find root cause — don't stop at surface bug. Use sequential thinking with 5 why's kaizen cycle.
- Systemic prevention > one-off fix.

## System Architecture

```
┌─────────────────────────────────────────────────────────────────────┐
│                     API Gateway REST (/v1/)                        │
│  POST /audit          → Step Functions (dual auth)                 │
│  ANY  /dashboard/*    → Dashboard Lambda (dual auth + CORS)        │
│  GET  /health         → Mock (200 OK)                              │
├─────────────────────────────────────────────────────────────────────┤
│                  WebSocket API (seo-agent-ws/v1)                   │
│  $connect/$disconnect/$default → WS Handler Lambda (JWT auth)      │
└────────────┬───────────────────────┬────────────────────────────────┘
             │                       │
     ┌───────▼───────┐      ┌───────▼────────┐
     │  Audit Pipeline│      │ Content Pipeline│
     │  (Step Funcs)  │      │ (Async Lambda)  │
     └───────┬───────┘      └───────┬────────┘
             │                       │
  ┌──────────┼──────────┐   ┌───────┼─────────┐
  ▼          ▼          ▼   ▼       ▼         ▼
Collect → Analyze → Report  Content  Publisher  WP Publisher
                            Agent    Agent      (Docker+Chromium)
```

## Lambda Functions

| # | Function | Runtime | Memory | Timeout | Trigger |
|---|----------|---------|--------|---------|---------|
| 1 | `seo-wordpress-collector` | Python 3.11 zip | 512 MB | 60s | Step Functions |
| 2 | `seo-analyzer` | Python 3.11 zip | 1024 MB | 30s | Step Functions Map |
| 3 | `seo-report-generator` | Python 3.11 zip | 1024 MB | 120s | Step Functions |
| 4 | `seo-content-agent` | Python 3.11 zip | 2048 MB | 10 min | Async invoke |
| 5 | `seo-dashboard-api` | Python 3.11 zip | 512 MB | 30s | API Gateway |
| 6 | `seo-publisher-agent` | Python 3.11 zip | 2048 MB | 10 min | Async invoke |
| 7 | `seo-wp-publisher` | Python 3.12 Docker | 2048 MB | 10 min | Sync/async invoke |
| 8 | `seo-ws-handler` | Python 3.11 zip | 256 MB | 10s | WebSocket API GW v2 |

## Bedrock Model IDs

| Context | Model ID | Notes |
|---------|----------|-------|
| Content Agent | `global.anthropic.claude-sonnet-4-5-20250929-v1:0` | Converse API, agentic loop |
| Publisher Agent | `global.anthropic.claude-sonnet-4-5-20250929-v1:0` | Converse API, max 30 turns |
| Content Tool | `global.anthropic.claude-sonnet-4-5-20250929-v1:0` | Section generation |
| Analyzer | `anthropic.claude-sonnet-4-5-20250514-v1:0` | Regional (eu-north-1) |
| Fallback | `amazon.nova-pro-v1:0` | Auto-fallback on Bedrock throttle |

- `global.` prefix = max availability, zero pricing premium. `us.` adds 10% surcharge.
- Prompt caching: `cachePoint` blocks in `system` + `tools` arrays.
- Token-efficient tools: `additionalModelRequestFields={"anthropic_beta": ["token-efficient-tools-2025-02-19"]}`

## Key Patterns

### LangChain Agent Architecture
- `create_react_agent` (LangGraph) with `ChatBedrockConverse` (langchain-aws)
- `create_bedrock_llm()` factory: 300s read timeout, 10 adaptive retries, uses `BEDROCK_RUNTIME_REGION` env var
- `strip_tool_inputs()` / `truncate_tool_result()` wrappers clean tool I/O (Claude 4.5 trailing newlines)
- `TokenBudgetCallback` tracks tokens, raises `TokenBudgetExceeded` when budget exceeded (default 200k)
- Handlers catch `TokenBudgetExceeded` specifically — graceful failure without re-raising
- `StructuredTool.from_function()` wraps tool source files via `langchain_tools.py` (source files unmodified)

### Progress Tracking (Two-Layer Architecture)
- **`ProgressNotifier`** (`agents/progress.py`): standalone base class — no LangChain dependency
  - Used directly by WP Publisher Docker Lambda (which doesn't install LangChain)
- **`DynamoDBProgressCallback`** (`agents/callbacks.py`): inherits `ProgressNotifier` + LangChain `BaseCallbackHandler`
  - Adds LangChain hooks: `on_tool_start()`, `on_tool_end()`, `on_llm_end()`
  - Used by Content Agent and Publisher Agent
- Both layers: best-effort broadcasting (failures logged, never crash caller)

### Firecrawl Integration
- Replaced Semrush ($99/mo) + SerpAPI ($50/mo) with Firecrawl Cloud API
- SDK: `firecrawl-py>=4.0.0` — V2 `Firecrawl` class via shared `firecrawl_client.py`
- Mock pattern: `@patch("seo_agent.agents.tools.firecrawl_client.Firecrawl")`
- Retry: `@retry_with_backoff(exceptions=RETRYABLE_ERRORS)` on all API calls
- Scrape uses `wait_for=5000` for JS-heavy pages
- Browser Sandbox: persistent cloud Chromium sessions via CDP (see `FIRECRAWL-BEST-PRACTICES.md` §14-15)

### Playwright / WP Publisher (Docker Lambda)
- Container: `public.ecr.aws/lambda/python:3.12` + Playwright Chromium
- Fresh `PlaywrightVerifier` per invocation (no singleton — browser dies between warm starts)
- Use `_verifier_context()` context manager to guarantee browser cleanup
- `PLAYWRIGHT_BROWSERS_PATH=/opt/pw-browsers`
- Build platform: `linux/amd64` (for Apple Silicon compatibility)
- Chromium args: `--no-sandbox --disable-dev-shm-usage --single-process --disable-gpu`
- 10 actions: `publish`, `elementor_publish`, `html_publish`, `verify`, `content_audit`, `update_post`, `unpublish`, `bulk_audit`, `optimize_rank_math`, `search_images`

### Elementor Builder
- HTMLParser-based parsing (no regex — ReDoS-safe)
- `_H2Splitter` splits HTML on `<h2>` boundaries, `_FAQExtractor` extracts Q&A pairs
- Full-width image layout: image widget above, text widget below (every even-numbered content section)
- FAQ toggle widget with JSON-LD schema markup
- Author bio card with photo, social links

### Rank Math SEO (migrated from Yoast)
- Meta fields: `rank_math_title`, `rank_math_description`, `rank_math_focus_keyword`
- Set via `wp_publisher.update_rank_math_meta()` after post creation
- Applied in both standard publish and Elementor publish flows

### WebSocket Real-Time Progress
- DynamoDB table: `seo-ws-connections` (PK: connection_id, SK: job_id) + GSI `job-index` (PK: job_id)
- Base record: SK=`"CONN"` stores user_id, connected_at; subscription records: SK=actual job_id
- TTL: 2 hours; removal policy: DESTROY (ephemeral)
- `ws_handler.py` routes: `$connect` (JWT auth), `$disconnect` (cleanup), `$default` (subscribe/unsubscribe)
- `DynamoDBProgressCallback` queries `job-index` GSI → pushes to all subscribed connections
- Stale connections: `GoneException` → auto-delete subscription record

### Authentication (Dual: Cognito JWT + API Key)
- **Lambda authorizer** (`auth_handler.py`): replaces CognitoUserPoolsAuthorizer for dual auth
- Path 1: `Authorization: Bearer <jwt>` → Cognito JWKS verification → `user_id` from `sub` claim
- Path 2: `X-API-Key: sak_xxx` → SHA256 hash → DynamoDB `seo-api-keys` lookup → `user_id`
- User Pool: `eu-north-1_QF6r7kySt`
- CORS origins: `https://aiagentssee.com`, `http://localhost:8080`, `http://127.0.0.1:8080`, `http://[::]:8080`

### Multi-Site Support
- **Site registry**: `seo-agent-sites` table (PK: `site_id`, GSI: `user-index`) — KMS CMK encrypted
- **Credential resolution**: `_get_wp_credentials(site_id=...)` — DynamoDB lookup with legacy Secrets Manager fallback
- **Site context**: `site_context.py` — module-level `set_site_id()`/`get_site_id()` for threading through agent tools

### DynamoDB Job Status Updates
- **Must use `update_item`** (not `put_item`) to preserve existing fields
- Use `expected_status` condition for safe transitions: `pending→processing→completed/failed`
- `ConditionalCheckFailedException` is caught and logged (not raised)
- Convert floats: `Decimal(str(value))`

### Image Sourcing (3-Tier Strategy)
- **Tier 1**: WordPress media library keyword search
- **Tier 2**: WordPress recent media (no keyword filter)
- **Tier 3**: Unsplash stock images (fallback)

### Testing with moto
- Use `@mock_aws` decorator (not context manager with fixtures)
- Reload modules that create boto3 resources at import time inside mock context
- Use `patch.object(module, "ClassName")` AFTER reload for class mocking

### Content Agent Handler
- Input validation via `_validate_event()`: keyword (required), tone, word_target (>=100)
- Job ID format: `content-{uuid_hex[:8]}` (from dashboard) or `content-YYYYMMDD-HHMMSS` (direct)
- **Job types**: `create` (default), `enhance` (improve existing), `optimize` (target 85+ SEO score)
- **Duplicate detection**: pre-flight S3 check by keyword; returns `skipped` if found (bypass with `force: true`)
- Agent's final text response is a SUMMARY (~130 words), NOT the article
- Actual article saved to S3 via `save_artifact` tool (2,000-3,000+ words)

### Publisher Agent Handler
- 3 modes: `enhance` (score + queue weak), `publish` (score → RAG → Elementor → audit → verify), `audit` (audit live → fix/unpublish)
- Max 30 Bedrock Converse turns per invocation

### WP Publisher Handler (Action Routing)
- Action dispatch: `event.get("action", "publish")` → `_handle_{action}(event)`
- `elementor_publish`: reads S3 → parse markdown → search media → build layout → create post → set Rank Math SEO
- `html_publish`: reads S3 → parse markdown → search media → build HTML template → create post → set Rank Math SEO
- All publish/elementor actions pass `expected_status="pending"` on initial status update

## Frontend Dashboard

Static HTML/JS at `seo-agent/frontend/`. Vanilla JavaScript + Tailwind CSS + glass-morphism.

**Pages:** `index.html` (dashboard), `articles.html` (article list), `agents.html` (agent management), `settings.html` (API URL config)

**Key JS modules:**
- `js/api.js` — `SEOApi` client + `JobProgressTracker` HTTP polling
- `js/ws.js` — `SEOWebSocket` class with exponential backoff reconnect (1s→30s)
- `js/progress.js` — `JobProgress` module: WebSocket-first, HTTP polling fallback
- `js/auth.js` — Cognito login/logout/getIdToken via `amazon-cognito-identity-js`

## Reference Documentation

| Document | Location | Content |
|----------|----------|---------|
| Firecrawl Best Practices | `FIRECRAWL-BEST-PRACTICES.md` | All endpoints, Browser Sandbox, LangChain integration patterns |
| LangChain Integration | `LANGCHAIN-INTEGRATION-ANALYSIS.md` | Post-migration architecture, agent comparison, Browser Sandbox integration plan |
| Bedrock Patterns | `.claude/BEDROCK-PATTERNS.md` | Model IDs, inference profiles, Converse vs InvokeModel |
| Lambda Warmup | `LAMBDA_WARMUP_GUIDE.md` | EventBridge rules for cold start elimination |
| Lambda Architecture | `seo-agent/docs/LAMBDA-ARCHITECTURE.md` | Per-Lambda specs, I/O, triggers, actions |
| SEO Agent Runbook | `seo-agent/docs/SEO-AGENT-RUNBOOK.md` | Operational runbook |
| Detailed SEO Agent docs | `seo-agent/CLAUDE.md` | API schemas, tool descriptions, scoring rules |
