# LangChain Integration — Post-Migration Reference

**Originally written:** 2026-02-16 (pre-migration analysis)
**Last updated:** 2026-02-19 (corrected to match implemented code)
**Scope:** ContentAgent, PublisherAgent, RankMathOptimizer
**Dependencies:** `langchain-core>=0.3.0`, `langchain-aws>=0.2.0`, `langgraph>=0.2.0`

---

## 1. Executive Summary

All three agents have been migrated from manual Bedrock Converse API loops to LangChain/LangGraph. Key outcomes:

- **Agent loop:** `create_react_agent` from `langgraph.prebuilt` replaces 3 identical agentic loops
- **Tool wrapping:** `StructuredTool.from_function()` in centralized `langchain_tools.py` — zero tool source file modifications
- **Token budget:** Custom `TokenBudgetCallback` raises `TokenBudgetExceeded` when cumulative tokens exceed budget
- **Tool I/O cleaning:** `strip_tool_inputs()` + `truncate_tool_result()` wrappers in `agent_utils.py`
- **Real-time progress:** `DynamoDBProgressCallback` with built-in WebSocket broadcast — both HTTP polling and WebSocket are live
- **Token-efficient tools:** `additional_model_request_fields={"anthropic_beta": ["token-efficient-tools-2025-02-19"]}` passed to `ChatBedrockConverse`

**What stayed the same:** Lambda handlers, DynamoDB job status, S3 storage, CDK stack, WP Publisher Docker Lambda (except Rank Math optimizer), Playwright verifier, all 16 tool implementation function bodies.

---

## 2. Architecture After Migration

### 2.1 New Files

| File | Purpose |
|------|---------|
| `agents/agent_utils.py` | Shared factory (`create_bedrock_llm`), `TokenBudgetCallback`, `extract_response_text`, tool wrappers |
| `agents/langchain_tools.py` | `StructuredTool.from_function()` wrappers for all 16 tools, grouped by agent |
| `agents/callbacks.py` | `DynamoDBProgressCallback` with DynamoDB + WebSocket broadcast |
| `agents/rank_math_optimizer.py` | Extracted from `wp_publisher_handler.py` into standalone module |
| `handlers/ws_handler.py` | WebSocket API Gateway handler ($connect/$disconnect/$default) |
| `frontend/js/ws.js` | `SEOWebSocket` class with exponential backoff reconnect |
| `frontend/js/progress.js` | `JobProgress` module — WebSocket-first, HTTP polling fallback |

### 2.2 Modified Files

| File | What changed |
|------|-------------|
| `agents/content_agent.py` | Rewritten: system prompts + `create_react_agent` factory (156 lines, was ~459) |
| `agents/publisher_agent.py` | Rewritten: 3 system prompts + mode-based factory (130 lines, was ~492) |
| `handlers/content_agent_handler.py` | Agent invocation via `agent.invoke()` + callbacks |
| `handlers/publisher_agent_handler.py` | Agent invocation via `agent.invoke()` + callbacks |
| `pyproject.toml` | Added `langchain-core`, `langchain-aws`, `langgraph`, `PyJWT[cryptography]` |

### 2.3 Unchanged Files

All 16 tool source files in `agents/tools/` are completely unmodified. Lambda handlers retain all DynamoDB, S3, and validation logic. CDK stack unchanged for agent Lambdas (WebSocket API was added separately).

---

## 3. Implementation Details

### 3.1 Agent Loop — `create_react_agent` (LangGraph)

All three agents use `create_react_agent` from `langgraph.prebuilt`:

```python
from langgraph.prebuilt import create_react_agent
from langchain_core.messages import SystemMessage, HumanMessage

agent = create_react_agent(
    model=llm,
    tools=CONTENT_TOOLS,
    prompt=SystemMessage(content=SYSTEM_PROMPT),
)
result = agent.invoke(
    {"messages": [HumanMessage(content=prompt)]},
    config={"recursion_limit": MAX_TURNS * 2 + 2, "callbacks": [token_cb, progress_cb]},
)
response_text = extract_response_text(result)
```

**Key details:**
- `prompt` parameter takes a `SystemMessage` object (not a raw string)
- `recursion_limit = MAX_TURNS * 2 + 2` — LangGraph counts 2 steps per tool turn (LLM call + tool execution)
- `callbacks` list includes both `TokenBudgetCallback` and `DynamoDBProgressCallback`
- `extract_response_text()` walks messages backwards to find the last `AIMessage` with text content

### 3.2 Tool Wrapping — `StructuredTool.from_function()`

Tools are wrapped in `langchain_tools.py` using `StructuredTool.from_function()`, NOT the `@tool` decorator. This design keeps tool source files completely unmodified:

```python
# langchain_tools.py
from langchain_core.tools import StructuredTool
from .agent_utils import strip_tool_inputs, truncate_tool_result

from .tools.firecrawl_search_tool import search_web as _search_web

def _wrap(func):
    """Apply standard input stripping + output truncation."""
    return truncate_tool_result(strip_tool_inputs(func))

search_web = StructuredTool.from_function(
    func=_wrap(_search_web),
    name="search_web",
    description="Search the web for a keyword...",
)
```

**Why `StructuredTool.from_function()` instead of `@tool`:**
- Tool source files remain untouched — internal callers (e.g., `score_tool.py` calling `read_artifact` directly) continue to work unchanged
- `strip_tool_inputs()` automatically strips whitespace from string params (Claude 4.5 trailing newlines)
- `truncate_tool_result()` JSON-serializes and truncates dict returns at 30,000 chars

**Tool groups:**
```python
CONTENT_TOOLS = [
    search_web, scrape_competitor, generate_content,
    save_artifact, read_artifact, validate_published_page,
]

PUBLISHER_TOOL_GROUPS = {
    "enhance": [list_agent_articles, score_article, enhance_article],
    "publish": [list_agent_articles, score_article, publish_to_wordpress,
                elementor_publish, validate_published_page, content_audit,
                rag_quality_check, update_published_post, unpublish_post],
    "audit":   [list_agent_articles, score_article, content_audit,
                rag_quality_check, update_published_post, unpublish_post,
                enhance_article, map_site],
}
```

### 3.3 ChatBedrockConverse Factory

`create_bedrock_llm()` in `agent_utils.py` creates a shared LLM instance:

```python
from langchain_aws import ChatBedrockConverse
from botocore.config import Config

def create_bedrock_llm(
    model_id=None, region=None, temperature=0.7, max_tokens=16384,
) -> ChatBedrockConverse:
    model_id = model_id or os.environ.get("BEDROCK_MODEL_ID", DEFAULT_MODEL_ID)
    region = region or os.environ.get("BEDROCK_RUNTIME_REGION", DEFAULT_REGION)

    return ChatBedrockConverse(
        model=model_id,
        region_name=region,
        config=Config(
            read_timeout=300, connect_timeout=10,
            retries={"max_attempts": 10, "mode": "adaptive"},
        ),
        temperature=temperature,
        max_tokens=max_tokens,
        additional_model_request_fields={
            "anthropic_beta": ["token-efficient-tools-2025-02-19"],
        },
    )
```

**Configuration:**
- `global.anthropic.claude-sonnet-4-5-20250929-v1:0` via `BEDROCK_MODEL_ID` env var
- Region via `BEDROCK_RUNTIME_REGION` (defaults to `us-east-1` for global inference profiles)
- 300s read timeout + 10 adaptive retries (rate-limit-aware)
- Token-efficient tools beta reduces token usage for tool definitions

### 3.4 Token Budget Enforcement

`TokenBudgetCallback` in `agent_utils.py` tracks cumulative token usage across turns:

```python
class TokenBudgetCallback(BaseCallbackHandler):
    def __init__(self, max_tokens: int = 200_000):
        self.max_tokens = max_tokens
        self.cumulative_tokens = 0

    def on_llm_end(self, response, **kwargs):
        usage = _extract_usage(response)
        self.cumulative_tokens += input_tokens + output_tokens
        if self.cumulative_tokens > self.max_tokens:
            raise TokenBudgetExceeded(...)
```

- ContentAgent budget: 200,000 tokens (~$0.80 at Sonnet rates with cache)
- PublisherAgent budget: 100,000 tokens (~$0.30)
- RankMathOptimizer budget: 100,000 tokens (~$0.30)
- Handlers catch `TokenBudgetExceeded` specifically — graceful failure without re-raising

### 3.5 Result Extraction

```python
def extract_response_text(result: dict) -> str:
    """Walk messages backwards to find last AIMessage with text content."""
    for msg in reversed(result.get("messages", [])):
        if isinstance(msg, AIMessage) and isinstance(msg.content, str) and msg.content:
            return msg.content
    return ""
```

This replaces the doc's naive `result["messages"][-1].content` which would fail on tool call messages.

---

## 4. Real-Time Progress (Implemented)

Both HTTP polling (Strategy C) and WebSocket (Strategy A) are live in the codebase.

### 4.1 Architecture

```
Browser ←──WebSocket──→ API GW v2 (WSS) ←── ws_handler.py Lambda
   │                                              │
   └── GET /jobs/{id}/progress ──→ Dashboard Lambda ──→ DynamoDB
                                                          ↑
Agent Lambda ──→ DynamoDBProgressCallback ──→ DynamoDB (list_append)
                        │
                        └──→ post_to_connection() ──→ WebSocket clients
```

**Key design decision:** The agent Lambda pushes directly to WebSocket connections via `DynamoDBProgressCallback._broadcast()` — no DynamoDB Streams or separate push Lambda needed.

### 4.2 DynamoDBProgressCallback

`callbacks.py` — 4-parameter constructor with built-in WebSocket broadcast:

```python
class DynamoDBProgressCallback(BaseCallbackHandler):
    def __init__(self, table, job_id, ws_endpoint=None, ws_connections_table=None):
        self.table = table
        self.job_id = job_id
        self._turn = 0
        self._ws_endpoint = ws_endpoint
        self._ws_connections_table = ws_connections_table

    def on_tool_start(self, serialized, input_str, **kwargs):
        self._append_event({"type": "tool_start", "turn": self._turn,
                           "tool": serialized.get("name", "unknown"), ...})

    def on_tool_end(self, output, **kwargs):
        self._append_event({"type": "tool_end", "turn": self._turn,
                           "chars": len(str(output)), ...})

    def on_llm_end(self, response, **kwargs):
        self._turn += 1
        self._append_event({"type": "turn_complete", "turn": self._turn, ...})

    def _append_event(self, event):
        # DynamoDB list_append (atomic, append-only)
        self.table.update_item(
            Key={"job_id": self.job_id},
            UpdateExpression="SET progress = list_append(if_not_exists(progress, :empty), :events)",
            ExpressionAttributeValues={":events": [event], ":empty": []},
        )
        self._broadcast(event)  # WebSocket push (best-effort)

    def _broadcast(self, event):
        # Query job-index GSI for subscribed connections, post_to_connection each
        # GoneException → auto-delete stale subscription
```

All writes are best-effort — progress failures never crash the agent (logged at DEBUG level).

### 4.3 Handler Integration

Both handlers wire callbacks identically:

```python
table = dynamodb.Table(JOBS_TABLE)
token_cb = TokenBudgetCallback(max_tokens=MAX_TOKENS_PER_INVOCATION)
ws_endpoint = os.environ.get("WS_API_ENDPOINT") or None
ws_table = (
    dynamodb.Table(os.environ["WS_CONNECTIONS_TABLE"])
    if os.environ.get("WS_CONNECTIONS_TABLE") else None
)
progress_cb = DynamoDBProgressCallback(
    table=table, job_id=job_id,
    ws_endpoint=ws_endpoint, ws_connections_table=ws_table,
)
result = agent.invoke(
    {"messages": [HumanMessage(content=prompt)]},
    config={"recursion_limit": MAX_TURNS * 2 + 2, "callbacks": [token_cb, progress_cb]},
)
```

### 4.4 WebSocket Handler

Single `ws_handler.py` Lambda handles all WebSocket routes:

| Route | Action |
|-------|--------|
| `$connect` | Validate JWT (Cognito JWKS via `PyJWT`), store connection with PK=connection_id, SK="CONN" |
| `$disconnect` | Query all records for connection_id, delete each (base + subscriptions) |
| `$default` subscribe | Create record with SK=job_id (ownership check against jobs table) |
| `$default` unsubscribe | Delete record with PK=connection_id, SK=job_id |

**Table schema:** `seo-ws-connections` with composite key (PK=`connection_id`, SK=`job_id`), GSI `job-index` on `job_id`, TTL 2 hours.

### 4.5 Frontend

- `SEOWebSocket` class (`ws.js`) — exponential backoff reconnect (1s→30s), re-subscribes all active jobs on reconnect
- `JobProgressTracker` class (`api.js`) — HTTP polling at 3s intervals with `?since=` incremental param
- `JobProgress` module (`progress.js`) — WebSocket-first, HTTP polling fallback

### 4.6 Dashboard API Endpoint

`GET /dashboard/jobs/{id}/progress[?since=<timestamp>]` — reads `progress` attribute from DynamoDB job item, supports incremental polling via `since` filter.

---

## 5. Rank Math Optimizer (Extracted Module)

`rank_math_optimizer.py` was extracted from `wp_publisher_handler.py` into a standalone module that runs inside the WP Publisher Docker Lambda.

**Key difference from ContentAgent/PublisherAgent:** Tools are runtime-bound closures created by `wp_publisher_handler.py` (browser session, WP credentials), so `StructuredTool` objects are created dynamically at invocation time rather than imported from `langchain_tools.py`.

```python
def run_rank_math_optimizer(post_id, keyword, site_url, tool_functions, target_score=80):
    tracker = _ScoreTracker()
    tracked = _build_tracked_tools(tool_functions, tracker)

    tools = [
        StructuredTool.from_function(func=fn, name=name, description=TOOL_DESCRIPTIONS[name])
        for name, fn in tracked.items()
    ]

    llm = create_bedrock_llm()
    agent = create_react_agent(model=llm, tools=tools, prompt=SystemMessage(content=prompt))
    result = agent.invoke(
        {"messages": [HumanMessage(content=user_msg)]},
        config={"recursion_limit": MAX_TURNS * 2 + 2, "callbacks": [token_cb]},
    )
```

6 tools: `read_rank_math_score`, `search_web`, `scrape_competitor`, `regenerate_section`, `update_post_content`, `update_seo_meta`.

---

## 6. Dependencies

### 6.1 Actual Dependencies (`pyproject.toml`)

```toml
langchain-core>=0.3.0,<1.0
langchain-aws>=0.2.0,<1.0
langgraph>=0.2.0,<1.0
PyJWT[cryptography]>=2.8.0
```

**Note:** The full `langchain` package is NOT a dependency. Only `langchain-core` (messages, tools, callbacks) and `langchain-aws` (ChatBedrockConverse) are needed. `langgraph` is an explicit dependency used directly via `create_react_agent`.

### 6.2 Which Lambdas Need LangChain

| Lambda | Needs LangChain? | Reason |
|--------|-----------------|--------|
| `seo-content-agent` | YES | ContentAgent uses `create_react_agent` |
| `seo-publisher-agent` | YES | PublisherAgent uses `create_react_agent` |
| `seo-wp-publisher` (Docker) | YES | RankMathOptimizer uses `create_react_agent` |
| `seo-ws-handler` | NO | WebSocket routing only, no agent loop |
| `seo-dashboard-api` | NO | CRUD operations only |
| `seo-wordpress-collector` | NO | WP REST API client |
| `seo-analyzer` | NO | Direct Bedrock `invoke_model` (not Converse) |
| `seo-report-generator` | NO | Report generation |

---

## 7. What Was NOT Adopted (and Why)

### 7.1 `@tool` Decorator on Source Files — NO

The `@tool` decorator would have required modifying all 16 tool source files and would break internal callers that import tool functions directly. `StructuredTool.from_function()` in a centralized `langchain_tools.py` is cleaner.

### 7.2 LangSmith Observability — NO

CloudWatch already captures per-turn token usage, tool calls, and errors. LangSmith adds a SaaS dependency ($39/mo) without sufficient value for a 3-agent system.

### 7.3 Long-term Memory / Conversation History — NO

All agents are single-invocation stateless functions. State persists in S3 (articles) and DynamoDB (job status).

### 7.4 LCEL Chains — NO

Pipeline orchestration is Lambda-to-Lambda, not in-process chains. Each Lambda is independently deployed and scaled by AWS.

### 7.5 Context Editing Middleware — NO

No such middleware exists in LangChain. Token budget enforcement is handled by `TokenBudgetCallback`, and output truncation by the `truncate_tool_result()` wrapper.

---

## 8. Prompt Caching Status

**Pre-migration:** `cachePoint` blocks were injected into `system` and `toolConfig` arrays in the manual Converse API loop, providing ~85% latency and ~90% cost savings on turns 2+.

**Post-migration:** `ChatBedrockConverse` does not currently inject `cachePoint` blocks. This is a known gap. Potential approaches to restore caching:

1. **`additional_model_request_fields`** — May support passing cache config (needs validation)
2. **Custom message format** — Inject `cachePoint` into `SystemMessage` content blocks
3. **Upstream `langchain-aws` support** — Monitor for native cachePoint support in `ChatBedrockConverse`

**Impact:** Without caching, turns 2+ re-send the full system prompt and tool definitions, increasing latency and cost. For a 20-turn ContentAgent run, this is significant.

---

## 9. Net Impact

| Metric | Before | After | Change |
|--------|--------|-------|--------|
| Agent loop copies | 3 (manual Converse API) | 0 (`create_react_agent`) | Eliminated |
| Tool dispatch copies | 3 (manual `_process_tool_calls`) | 0 (LangGraph handles it) | Eliminated |
| Manual tool JSON specs | ~440 lines across 3 agents | 0 lines (auto-generated from signatures) | Eliminated |
| Tool source file changes | — | 0 files modified | Clean separation |
| New shared modules | 0 | 3 (`agent_utils`, `langchain_tools`, `callbacks`) | +544 lines of reusable code |
| WebSocket progress | Not implemented | Live (ws_handler + broadcast callback) | Full real-time |
| Dependencies added | boto3 only | + langchain-core, langchain-aws, langgraph, PyJWT | ~10 MB |
| Unit tests | ~884 (pre-migration) | 1,059 (post-migration) | +175 tests |

---

## 10. Agent Comparison Table

| Aspect | ContentAgent | PublisherAgent | RankMathOptimizer | BrowserAgent (planned) |
|--------|-------------|----------------|-------------------|----------------------|
| **File** | `content_agent.py` | `publisher_agent.py` | `rank_math_optimizer.py` | `browser_agent.py` |
| **Lines** | 156 | 130 | 238 | ~200 (estimated) |
| **Tools** | 6 (static, from `langchain_tools.py`) | 9-10 per mode (static) | 6 (dynamic, runtime-bound) | 7 (dynamic, session-bound) |
| **Modes** | 2 (create, enhance) | 3 (enhance, publish, audit) | 1 (optimize) | 1 (research) |
| **MAX_TURNS** | 20 | 30 | 30 | 20 |
| **Token budget** | 200,000 | 100,000 | 100,000 | 100,000 |
| **Progress callback** | Yes (DynamoDB + WS) | Yes (DynamoDB + WS) | No (runs inside WP Publisher) | Yes (DynamoDB + WS) |
| **LLM factory** | `create_bedrock_llm()` | `create_bedrock_llm()` | `create_bedrock_llm()` | `create_bedrock_llm()` |
| **Runs in** | Content Agent Lambda | Publisher Agent Lambda | WP Publisher Docker Lambda | Content/Publisher Lambda |
| **Browser** | None | Via WP Publisher invoke | Local PlaywrightVerifier | Firecrawl Browser Sandbox |

---

## 11. Browser Sandbox Integration (Firecrawl)

### 11.1 Opportunity

Firecrawl's **Browser Sandbox** provides cloud-hosted, persistent Chromium sessions via CDP. This is directly relevant to Ace.AI because:

- The project already uses Firecrawl for scraping/search (tools in `langchain_tools.py`)
- The project already runs browser automation via PlaywrightVerifier (Docker Lambda)
- Browser Sandbox could enable **new agent capabilities** without Docker Lambda overhead

### 11.2 Architecture Fit: The Rank Math Optimizer Pattern

Browser Sandbox tools are **stateful** — they require a persistent session ID across multiple tool calls. This is the same pattern as the Rank Math Optimizer, which creates runtime-bound closures tied to a live PlaywrightVerifier session.

**Existing pattern (Rank Math Optimizer):**
```
Handler creates browser session → Tool closures capture session → Agent uses tools → Handler cleans up
```

**Browser Sandbox follows the same pattern:**
```
Handler creates Firecrawl session → Tool closures capture session_id → Agent uses tools → Handler deletes session
```

### 11.3 Tool Implementation — Runtime-Bound Closures

Following the established `rank_math_optimizer.py` pattern, browser tools would be created dynamically at invocation time with session state captured via closures:

```python
# In a handler or agent factory function
from firecrawl import Firecrawl
from langchain_core.tools import StructuredTool
from langgraph.prebuilt import create_react_agent
from langchain_core.messages import SystemMessage, HumanMessage
from .agent_utils import create_bedrock_llm, TokenBudgetCallback

def create_browser_agent(firecrawl_api_key: str, target_urls: list[str]):
    """Create an agent with Firecrawl Browser Sandbox tools."""
    app = Firecrawl(api_key=firecrawl_api_key)

    # 1. Create persistent browser session
    session = app.browser(ttl=300, activity_ttl=120)
    session_id = session.id

    # 2. Define tool functions as closures bound to session
    def browser_navigate(url: str) -> str:
        """Navigate the browser to a URL and return the page title."""
        result = app.browser_execute(session_id, {
            "code": f'agent-browser open {url}',
            "language": "bash",
        })
        return result.get("result", "Navigation complete")

    def browser_snapshot() -> str:
        """Get accessibility tree with interactive element refs."""
        result = app.browser_execute(session_id, {
            "code": "agent-browser snapshot -i -c",
            "language": "bash",
        })
        return result.get("result", "")

    def browser_click(element_ref: str) -> str:
        """Click an element by its @ref ID from snapshot."""
        result = app.browser_execute(session_id, {
            "code": f"agent-browser click {element_ref}",
            "language": "bash",
        })
        return result.get("result", "Click complete")

    def browser_type(element_ref: str, text: str) -> str:
        """Type text into an element by its @ref ID."""
        result = app.browser_execute(session_id, {
            "code": f'agent-browser fill {element_ref} "{text}"',
            "language": "bash",
        })
        return result.get("result", "Text entered")

    def browser_scrape() -> str:
        """Scrape the current page content."""
        result = app.browser_execute(session_id, {
            "code": "agent-browser scrape",
            "language": "bash",
        })
        return result.get("result", "")

    def browser_screenshot() -> str:
        """Take a screenshot of the current page state."""
        result = app.browser_execute(session_id, {
            "code": "agent-browser screenshot",
            "language": "bash",
        })
        return result.get("result", "Screenshot captured")

    def browser_execute_python(code: str) -> str:
        """Execute Playwright Python code in the browser session."""
        result = app.browser_execute(session_id, {
            "code": code,
            "language": "python",
        })
        return result.get("result", "")

    # 3. Wrap as StructuredTool objects (same pattern as rank_math_optimizer.py)
    TOOL_DESCRIPTIONS = {
        "browser_navigate": "Navigate the browser to a URL. Returns page title.",
        "browser_snapshot": "Get interactive elements with @ref IDs for clicking/typing.",
        "browser_click": "Click an element by @ref ID (e.g., '@e5') from snapshot.",
        "browser_type": "Clear and type text into an element by @ref ID.",
        "browser_scrape": "Extract the current page content as text.",
        "browser_screenshot": "Capture the current visual state of the page.",
        "browser_execute_python": "Run Playwright Python code for advanced automation.",
    }

    tool_functions = {
        "browser_navigate": browser_navigate,
        "browser_snapshot": browser_snapshot,
        "browser_click": browser_click,
        "browser_type": browser_type,
        "browser_scrape": browser_scrape,
        "browser_screenshot": browser_screenshot,
        "browser_execute_python": browser_execute_python,
    }

    tools = [
        StructuredTool.from_function(
            func=fn, name=name, description=TOOL_DESCRIPTIONS[name],
        )
        for name, fn in tool_functions.items()
    ]

    # 4. Create agent
    llm = create_bedrock_llm()
    agent = create_react_agent(
        model=llm,
        tools=tools,
        prompt=SystemMessage(content=BROWSER_SYSTEM_PROMPT),
    )

    return agent, session_id, app  # Caller responsible for cleanup
```

### 11.4 Handler Integration

Following the handler patterns in `content_agent_handler.py` and `publisher_agent_handler.py`:

```python
def _handle_browser_research(event: dict) -> dict:
    """Browser-based competitive research via Firecrawl Sandbox."""
    job_id = event["job_id"]
    firecrawl_key = _get_secret("FIRECRAWL_API_KEY")

    table = dynamodb.Table(JOBS_TABLE)
    _update_status(table, job_id, "processing", expected_status="pending")

    token_cb = TokenBudgetCallback(max_tokens=100_000)
    progress_cb = DynamoDBProgressCallback(
        table=table, job_id=job_id,
        ws_endpoint=os.environ.get("WS_API_ENDPOINT"),
        ws_connections_table=ws_table,
    )

    agent = None
    session_id = None
    fc_app = None
    try:
        agent, session_id, fc_app = create_browser_agent(
            firecrawl_api_key=firecrawl_key,
            target_urls=event.get("urls", []),
        )
        result = agent.invoke(
            {"messages": [HumanMessage(content=event["prompt"])]},
            config={
                "recursion_limit": MAX_TURNS * 2 + 2,
                "callbacks": [token_cb, progress_cb],
            },
        )
        response_text = extract_response_text(result)
        _update_status(table, job_id, "completed")
        return {"job_id": job_id, "status": "completed", "response": response_text}

    except TokenBudgetExceeded:
        _update_status(table, job_id, "completed")
        return {"job_id": job_id, "status": "completed", "response": "Budget exhausted"}

    finally:
        # Always cleanup browser session (same as PlaywrightVerifier.close())
        if fc_app and session_id:
            try:
                fc_app.delete_browser(session_id)
            except Exception:
                logger.warning("Failed to cleanup browser session %s", session_id)
```

### 11.5 Why Runtime-Bound Closures (Not Static Tools)

The same reasoning as Rank Math Optimizer applies:

| Approach | Works? | Why / Why Not |
|----------|--------|---------------|
| Static tools in `langchain_tools.py` | NO | Session ID unknown at import time |
| `@tool` decorator on source files | NO | Violates "no source file modifications" principle |
| `ToolRuntime` state injection | PARTIAL | LangGraph supports it, but adds coupling to graph state |
| **Runtime-bound closures** | **YES** | Proven pattern, session captured at creation, clean cleanup |

### 11.6 Integration Points with Existing Agents

Browser Sandbox tools don't replace existing agents — they extend them with new capabilities:

| Agent | Current Browser Access | With Browser Sandbox |
|-------|----------------------|---------------------|
| **ContentAgent** | None (content tools only) | Add `browser_scrape` for JS-heavy competitor analysis |
| **PublisherAgent** | Via WP Publisher Lambda invocation | Add browser tools for live page interaction before/after publish |
| **RankMathOptimizer** | Local PlaywrightVerifier (Docker) | Could migrate to Firecrawl Sandbox — eliminates Docker Chromium dependency |

**ContentAgent enhancement example:**
```python
# In content_agent.py — add browser tools to optimize mode
def create_content_agent(system_prompt=None, extra_tools=None, browser_tools=None):
    tools = list(CONTENT_TOOLS) + (extra_tools or []) + (browser_tools or [])
    # ... rest unchanged
```

**Handler passes browser tools when needed:**
```python
if event.get("enable_browser"):
    agent, session_id, fc_app = create_browser_agent(firecrawl_key, [])
    browser_tools = agent.tools  # Extract tool list
    content_agent = create_content_agent(
        extra_tools=browser_tools,
    )
```

### 11.7 Comparison: PlaywrightVerifier (Docker) vs Firecrawl Browser Sandbox

| Aspect | PlaywrightVerifier (current) | Firecrawl Browser Sandbox |
|--------|----------------------------|--------------------------|
| **Runtime** | Docker Lambda (2048 MB, 10 min) | Cloud-hosted (no Lambda infra) |
| **Chromium** | Bundled in container (~400 MB) | Managed by Firecrawl |
| **Build** | `linux/amd64` Docker build | No build needed |
| **Cold start** | ~8-12s (Docker container init) | ~2-3s (API call) |
| **Session lifetime** | Lambda invocation (~10 min max) | 30s–1hr (configurable TTL) |
| **Concurrent sessions** | 1 per Lambda instance | Up to 20 |
| **Cost model** | Lambda compute (per ms) | 2 credits/min (~$0.002/min) |
| **Live debugging** | CloudWatch logs only | Live View URL (embeddable stream) |
| **CDP access** | No (local only) | Yes (WebSocket URL) |
| **WP admin login** | Cookie-based via Playwright | Same — via `agent-browser` commands |
| **Rank Math score reading** | Direct DOM access | Same — via `agent-browser snapshot` + parse |

### 11.8 Token Budget Considerations

Browser tools produce verbose output (especially `snapshot` and `scrape`). Apply the existing `truncate_tool_result()` pattern:

```python
from .agent_utils import strip_tool_inputs, truncate_tool_result

def _wrap_browser(func):
    """Apply standard wrappers + stricter truncation for browser output."""
    return truncate_tool_result(strip_tool_inputs(func), max_chars=15_000)
```

**Recommended budgets:**
- Browser-only research agent: 100,000 tokens
- ContentAgent + browser tools: 250,000 tokens (browser adds ~50K overhead)
- RankMath migration to Sandbox: 100,000 tokens (same as current)

### 11.9 Progress Tracking

Browser tool calls are automatically tracked by `DynamoDBProgressCallback` — no changes needed:

```
on_tool_start: {"type": "tool_start", "tool": "browser_navigate", "turn": 3}
on_tool_end:   {"type": "tool_end", "tool": "browser_navigate", "chars": 42, "turn": 3}
on_tool_start: {"type": "tool_start", "tool": "browser_snapshot", "turn": 3}
on_tool_end:   {"type": "tool_end", "tool": "browser_snapshot", "chars": 8500, "turn": 3}
```

The existing WebSocket broadcast pushes these events to connected frontend clients in real time.

### 11.10 MCP Adapter Alternative

LangChain supports loading MCP tools via `langchain_mcp_adapters`. Since Firecrawl Browser is available as MCP tools, this is an alternative integration path:

```python
from langchain_mcp_adapters.client import MultiServerMCPClient
from langchain_mcp_adapters.tools import load_mcp_tools

async with MultiServerMCPClient({"firecrawl": {...}}) as client:
    async with client.session("firecrawl") as session:
        tools = await load_mcp_tools(session)
        # Filter to browser tools only
        browser_tools = [t for t in tools if "browser" in t.name]
```

**Trade-off:** MCP adapters provide auto-discovery but add async complexity and a dependency (`langchain-mcp-adapters`). The runtime-bound closure pattern is simpler and consistent with existing code.

### 11.11 Recommended Approach

**Phase 1 — Standalone browser research agent** (lowest risk):
- New handler function in `wp_publisher_handler.py` or a new `browser_agent_handler.py`
- Runtime-bound closures following `rank_math_optimizer.py` pattern
- `DynamoDBProgressCallback` for real-time tracking
- Use cases: competitive research, SPA scraping, authenticated site access

**Phase 2 — Browser tools as ContentAgent extras** (medium risk):
- Pass browser tools via `extra_tools` parameter to `create_content_agent()`
- Handler creates session, passes tools, cleans up in `finally` block
- Use case: JS-heavy competitor analysis during content creation

**Phase 3 — Migrate RankMathOptimizer to Firecrawl Sandbox** (higher risk, higher reward):
- Replace local PlaywrightVerifier with Firecrawl Browser session
- Eliminates Docker Chromium dependency (~400 MB container savings)
- Requires validation that `agent-browser snapshot` can read Rank Math DOM elements
- Live View URL enables visual debugging of optimization loops
