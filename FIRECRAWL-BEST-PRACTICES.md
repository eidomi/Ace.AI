# Firecrawl Best Practices

Comprehensive guide for using Firecrawl across various web scraping and data extraction tasks.

**Source**: Compiled from official Firecrawl documentation (docs.firecrawl.dev) — February 2026.

---

## Table of Contents

1. [Choosing the Right Endpoint](#1-choosing-the-right-endpoint)
2. [Scraping a Single Page](#2-scraping-a-single-page)
3. [Structured Data Extraction (JSON Mode)](#3-structured-data-extraction-json-mode)
4. [Crawling Entire Websites](#4-crawling-entire-websites)
5. [Mapping & URL Discovery](#5-mapping--url-discovery)
6. [Batch Scraping Multiple URLs](#6-batch-scraping-multiple-urls)
7. [Agent (Autonomous Research)](#7-agent-autonomous-research)
8. [Handling JavaScript-Rendered Pages (SPAs)](#8-handling-javascript-rendered-pages-spas)
9. [Page Actions (Login, Click, Scroll)](#9-page-actions-login-click-scroll)
10. [Performance & Caching](#10-performance--caching)
11. [Error Handling & Troubleshooting](#11-error-handling--troubleshooting)
12. [Cost Optimization](#12-cost-optimization)
13. [MCP Server Usage (Claude Code)](#13-mcp-server-usage-claude-code)
14. [Browser Sandbox (Persistent Sessions)](#14-browser-sandbox-persistent-sessions)
15. [LangChain Agent Integration](#15-langchain-agent-integration)

---

## 1. Choosing the Right Endpoint

| Scenario | Endpoint | Why |
|----------|----------|-----|
| Extract data from a known URL | `/scrape` (JSON mode) | Cheapest (1 credit), synchronous, predictable |
| Read full page content | `/scrape` (markdown) | Returns clean markdown, no LLM cost |
| Discover all URLs on a site | `/map` | Fast sitemap + link discovery |
| Scrape an entire site section | `/crawl` | Follows links, respects depth/path filters |
| Extract from multiple known URLs | `/batch/scrape` | Parallel processing, async job |
| Research — don't know the URL | `/agent` | Autonomous web search + extraction |
| Extract from domain with wildcards | `/agent` with URLs | Successor to `/extract` |
| Multi-step interaction (login, forms, pagination) | `/browser` | Persistent CDP session, 2 credits/min |

**Decision flowchart:**
```
Do you know the exact URL(s)?
  NO  --> Use /agent (autonomous discovery)
  YES --> Need multi-step interaction (login, clicks, forms)?
            YES --> /browser (persistent session)
            NO  --> Single page?
                      YES --> /scrape with JSON mode
                      NO  --> /batch/scrape (known URLs) or /crawl (follow links)
```

---

## 2. Scraping a Single Page

### Best Practices

- **Use `onlyMainContent: true`** to skip navigation, footers, and sidebars
- **Set `timeout`** (default 30s) — increase to 60-120s for slow sites
- **Choose the right format**: `markdown` for reading, `json` for extraction, `html` for raw content

### Python Example
```python
from firecrawl import Firecrawl

app = Firecrawl(api_key="fc-YOUR-API-KEY")

result = app.scrape(
    'https://example.com/article',
    formats=['markdown'],
    only_main_content=True,
    timeout=60000
)
print(result.markdown)
```

### cURL Example
```bash
curl -X POST https://api.firecrawl.dev/v2/scrape \
  -H 'Content-Type: application/json' \
  -H 'Authorization: Bearer YOUR_API_KEY' \
  -d '{
    "url": "https://example.com/article",
    "formats": ["markdown"],
    "onlyMainContent": true,
    "timeout": 60000
  }'
```

### When to Use Each Format

| Format | Use Case | Notes |
|--------|----------|-------|
| `markdown` | Full page content for LLMs | Clean, no boilerplate |
| `html` | When you need DOM structure | Preserves tags and attributes |
| `rawHtml` | Debugging, raw source | Includes scripts, styles |
| `screenshot` | Visual verification | Returns base64 image |
| `links` | Extract all hyperlinks | URL + anchor text |
| `json` | Structured extraction | Requires prompt or schema |

---

## 3. Structured Data Extraction (JSON Mode)

### Best Practices

- **Always use JSON format with a schema** when extracting specific data points — never markdown
- **Define a strict schema** for predictable output structure
- **Use `prompt` without schema** when structure isn't known upfront (LLM decides)
- **Combine prompt + schema** for best results: prompt guides extraction, schema enforces types

### With Schema (Recommended)
```python
from firecrawl import Firecrawl
from pydantic import BaseModel

app = Firecrawl(api_key="fc-YOUR-API-KEY")

class ProductInfo(BaseModel):
    name: str
    price: float
    in_stock: bool
    description: str

result = app.scrape(
    'https://example.com/product/123',
    formats=[{
        "type": "json",
        "schema": ProductInfo.model_json_schema()
    }],
    only_main_content=True,
    timeout=120000
)
print(result.json)
```

### With Prompt Only (Flexible)
```python
result = app.scrape(
    'https://example.com/pricing',
    formats=[{
        "type": "json",
        "prompt": "Extract all pricing tiers with their features and monthly costs."
    }]
)
```

### With Prompt + Schema (Best of Both)
```bash
curl -X POST https://api.firecrawl.dev/v2/scrape \
  -H 'Content-Type: application/json' \
  -H 'Authorization: Bearer YOUR_API_KEY' \
  -d '{
    "url": "https://example.com/api-docs",
    "formats": [{
      "type": "json",
      "prompt": "Extract the authentication endpoint parameters",
      "schema": {
        "type": "object",
        "properties": {
          "parameters": {
            "type": "array",
            "items": {
              "type": "object",
              "properties": {
                "name": { "type": "string" },
                "type": { "type": "string" },
                "required": { "type": "boolean" },
                "description": { "type": "string" }
              }
            }
          }
        }
      }
    }]
  }'
```

---

## 4. Crawling Entire Websites

### Best Practices

- **Set `limit`** — default is 10,000 pages; start low (50-100) and increase if needed
- **Use `maxDiscoveryDepth`** to control how deep the crawler goes (0 = root + sitemap only)
- **Use `includePaths` / `excludePaths`** regex patterns to target specific sections
- **Set `deduplicateSimilarURLs: true`** to avoid scraping paginated/parameterized duplicates
- **Use `ignoreQueryParameters: true`** to treat `?page=1` and `?page=2` as same path
- **Use `sitemap: "only"`** when the site has a good sitemap — faster than HTML discovery
- **Set `delay`** between scrapes for rate-limit-sensitive sites
- **Crawl responses can be very large** — use `/map` + `/batch/scrape` for better token control

### Example: Crawl Blog Section
```python
from firecrawl import Firecrawl

app = Firecrawl(api_key="fc-YOUR-API-KEY")

result = app.crawl(
    'https://example.com/blog',
    limit=50,
    max_discovery_depth=2,
    include_paths=["^/blog/.*$"],
    exclude_paths=["^/blog/tags/.*$", "^/blog/archive/.*$"],
    deduplicate_similar_urls=True,
    scrape_options={
        'formats': ['markdown'],
        'only_main_content': True
    }
)

for page in result.data:
    print(f"URL: {page.metadata.source_url}")
    print(f"Content: {page.markdown[:200]}...")
```

### cURL Example
```bash
curl -X POST https://api.firecrawl.dev/v2/crawl \
  -H 'Content-Type: application/json' \
  -H 'Authorization: Bearer YOUR_API_KEY' \
  -d '{
    "url": "https://example.com/blog",
    "includePaths": ["^/blog/.*$"],
    "excludePaths": ["^/admin/.*$"],
    "maxDiscoveryDepth": 2,
    "limit": 50,
    "deduplicateSimilarURLs": true,
    "ignoreQueryParameters": true,
    "scrapeOptions": {
      "formats": ["markdown"],
      "onlyMainContent": true
    }
  }'
```

### Key Parameters

| Parameter | Default | Description |
|-----------|---------|-------------|
| `limit` | 10,000 | Max pages to crawl |
| `maxDiscoveryDepth` | unlimited | Link-following depth (0 = start page + sitemap) |
| `sitemap` | `"include"` | `"include"`, `"skip"`, or `"only"` |
| `includePaths` | none | Regex whitelist for URL paths |
| `excludePaths` | none | Regex blacklist for URL paths |
| `crawlEntireDomain` | false | Follow sibling/parent URLs, not just children |
| `allowExternalLinks` | false | Follow links to other domains |
| `allowSubdomains` | false | Follow subdomain links |
| `delay` | none | Seconds between page scrapes |

---

## 5. Mapping & URL Discovery

### Best Practices

- **Use `/map` before `/crawl`** to understand site structure and plan your crawl
- **Use `search` parameter** to find specific pages within large sites
- **Use `/map` when scrape returns empty** — the content may be on a different URL
- **Results are ordered by relevance** when using `search`
- **`/map` is fast and cheap** — use it liberally for reconnaissance

### Example: Discover URLs
```python
from firecrawl import Firecrawl

app = Firecrawl(api_key="fc-YOUR-API-KEY")

# Discover all URLs
result = app.map('https://docs.example.com')
print(f"Found {len(result.links)} URLs")

# Search for specific content
result = app.map(
    'https://docs.example.com',
    search="webhook",
    limit=20
)
for link in result.links:
    print(link.url)
```

### cURL Example
```bash
# Map with search
curl -X POST https://api.firecrawl.dev/v2/map \
  -H 'Content-Type: application/json' \
  -H 'Authorization: Bearer YOUR_API_KEY' \
  -d '{
    "url": "https://docs.example.com",
    "search": "authentication",
    "limit": 50,
    "sitemap": "include"
  }'
```

### CLI: Quick URL Discovery
```bash
# Find all blog posts and save to file
firecrawl map https://example.com --search "blog" -o blog-urls.txt
```

### Map + Scrape Pattern (Recommended Workflow)

When you need content from a large site but don't know exact URLs:

```python
# Step 1: Map to find relevant URLs
map_result = app.map('https://docs.example.com', search="API authentication")

# Step 2: Scrape the most relevant URLs
for link in map_result.links[:5]:
    page = app.scrape(link.url, formats=['markdown'], only_main_content=True)
    print(page.markdown)
```

---

## 6. Batch Scraping Multiple URLs

### Best Practices

- **Use batch scrape when you have a list of known URLs** — more efficient than individual scrapes
- **Supports both synchronous and async** modes
- **Combine with JSON schema** for structured extraction across all pages
- **Use `start_batch_scrape()` for large batches** — returns job ID for polling

### Python Example
```python
from firecrawl import Firecrawl

app = Firecrawl(api_key="fc-YOUR-API-KEY")

# Synchronous batch scrape
result = app.batch_scrape(
    ['https://example.com/page1', 'https://example.com/page2', 'https://example.com/page3'],
    formats=[{
        'type': 'json',
        'prompt': 'Extract the title and main content.',
        'schema': {
            'type': 'object',
            'properties': {
                'title': {'type': 'string'},
                'content': {'type': 'string'}
            },
            'required': ['title', 'content']
        }
    }]
)

for page in result.data:
    print(page.json)
```

### Async Batch (Large Jobs)
```python
# Start the job
job = app.start_batch_scrape(
    urls,
    formats=[{'type': 'json', 'prompt': '...', 'schema': schema}]
)

# Poll for results
import time
while True:
    status = app.get_batch_scrape_status(job.id)
    if status.status == 'completed':
        break
    time.sleep(5)

print(status.data)
```

---

## 7. Agent (Autonomous Research)

### Best Practices

- **Use `/agent` when you don't know which URLs contain your data** — it searches autonomously
- **Provide URLs to constrain scope** — optional but improves speed and reduces cost
- **Use `spark-1-mini`** for cost savings (60% cheaper), `spark-1-pro` for higher accuracy
- **Set `maxCredits`** to cap spending on a single agent run
- **Use `strictConstrainToURLs: true`** when you want the agent to only visit provided URLs
- **Agent is async** — poll `firecrawl_agent_status` every 15-30 seconds
- **Be patient**: complex research takes 1-5 minutes; keep polling for at least 2-3 minutes
- **5 free runs/day** on the free tier

### Python Example
```python
from firecrawl import Firecrawl
from pydantic import BaseModel, Field
from typing import List, Optional

app = Firecrawl(api_key="fc-YOUR-API-KEY")

class Competitor(BaseModel):
    name: str
    pricing: Optional[str] = None
    key_features: List[str] = Field(default_factory=list)

class CompetitorAnalysis(BaseModel):
    competitors: List[Competitor]

result = app.agent(
    prompt="Find the top 5 competitors to Firecrawl for web scraping, including their pricing and key features",
    schema=CompetitorAnalysis,
    model="spark-1-mini",
    max_credits=20
)

for c in result.data.competitors:
    print(f"{c.name}: {c.pricing} - {', '.join(c.key_features)}")
```

### With URL Constraints
```python
result = app.agent(
    urls=["https://docs.competitor.com"],
    prompt="Extract all API endpoints from the documentation",
    schema=APIEndpointsSchema,
    strict_constrain_to_urls=True,
    model="spark-1-pro"
)
```

### Decision: Agent vs Scrape vs Crawl

| Signal | Use Agent | Use Scrape | Use Crawl |
|--------|-----------|------------|-----------|
| Know exact URL? | No | Yes | Sort of |
| Need discovery? | Yes | No | Within site |
| Budget-sensitive? | No (dynamic) | Yes (1 credit) | Moderate |
| Synchronous needed? | No | Yes | No |
| Multiple domains? | Yes | No | No |

---

## 8. Handling JavaScript-Rendered Pages (SPAs)

### Best Practices

When a scrape returns empty, minimal, or just navigation content, the page is likely JavaScript-rendered. Try these steps **in order**:

#### Step 1: Add `waitFor`
```json
{
  "url": "https://spa-app.com/dashboard",
  "formats": ["markdown"],
  "waitFor": 5000
}
```
Start with 5000ms, increase to 10000ms if needed.

#### Step 2: Try a Different URL
If the URL has a hash fragment (`#section`), try the base URL or a direct page URL.

#### Step 3: Use Map to Find the Right Page
```json
{
  "url": "https://docs.example.com/reference",
  "search": "webhook parameters"
}
```
Large documentation sites spread content across multiple URLs. Map finds the right one.

#### Step 4: Use Agent (Last Resort)
```python
result = app.agent(
    urls=["https://spa-app.com"],
    prompt="Extract the dashboard metrics from this SPA",
    schema=DashboardSchema,
    model="spark-1-pro"
)
```

---

## 9. Page Actions (Login, Click, Scroll)

### Best Practices

- **Use actions to interact with pages before scraping** — login, accept cookies, load more content
- **Always add `wait` after `click`** — pages need time to load new content
- **Use `screenshot` after actions** to verify the page state
- **Action types**: `write`, `press`, `click`, `wait`, `scroll`, `screenshot`, `scrape`, `executeJavascript`

### Login Flow Example
```python
from firecrawl import Firecrawl

app = Firecrawl(api_key="fc-YOUR-API-KEY")

result = app.scrape(
    url="https://example.com/login",
    formats=["markdown"],
    actions=[
        {"type": "write", "text": "user@example.com"},
        {"type": "press", "key": "Tab"},
        {"type": "write", "text": "password123"},
        {"type": "click", "selector": 'button[type="submit"]'},
        {"type": "wait", "milliseconds": 2000},
        {"type": "screenshot", "fullPage": True},
    ]
)
```

### Infinite Scroll Pattern
```python
result = app.scrape(
    url="https://example.com/feed",
    formats=["markdown"],
    actions=[
        {"type": "scroll", "direction": "down"},
        {"type": "wait", "milliseconds": 1000},
        {"type": "scroll", "direction": "down"},
        {"type": "wait", "milliseconds": 1000},
        {"type": "scroll", "direction": "down"},
        {"type": "wait", "milliseconds": 1000},
    ]
)
```

### Cookie Banner Dismissal
```python
result = app.scrape(
    url="https://example.com",
    formats=["markdown"],
    actions=[
        {"type": "wait", "milliseconds": 1000},
        {"type": "click", "selector": "#accept-cookies"},
        {"type": "wait", "milliseconds": 500},
    ]
)
```

### Action Reference

| Action | Required Params | Description |
|--------|----------------|-------------|
| `write` | `text` | Type text into focused element |
| `press` | `key` | Press a keyboard key (Tab, Enter, etc.) |
| `click` | `selector` | Click element matching CSS selector |
| `wait` | `milliseconds` | Pause execution |
| `scroll` | `direction` (up/down) | Scroll the page |
| `screenshot` | `fullPage` (optional) | Capture current page state |
| `scrape` | - | Scrape current page state mid-actions |
| `executeJavascript` | `script` | Run arbitrary JS |

---

## 10. Performance & Caching

### Best Practices

- **Use `maxAge` for 500% speed improvement** — serves cached data if recently scraped
- **Default cache is 2 days** (172,800,000 ms)
- **Set `maxAge: 0` for fresh content** — bypasses cache entirely
- **Set `storeInCache: false`** to skip caching for one-time scrapes
- **Use `onlyMainContent: true`** to reduce response size and processing time

### Cache Configuration
```python
# Use cached data if less than 1 hour old (fast)
result = app.scrape(
    'https://example.com',
    formats=['markdown'],
    max_age=3600000  # 1 hour in ms
)

# Always fetch fresh content (slow but current)
result = app.scrape(
    'https://example.com',
    formats=['markdown'],
    max_age=0
)

# 10-minute cache window (balanced)
result = app.scrape(
    'https://example.com',
    formats=['markdown'],
    max_age=600000
)
```

### Crawl with Caching
```python
# Crawl with cached scraping — huge speed boost for repeat crawls
result = app.crawl(
    'https://example.com',
    limit=100,
    scrape_options={
        'formats': ['markdown'],
        'max_age': 3600000  # 1 hour cache
    }
)
```

### Cache Values Reference

| `maxAge` Value | Duration | Use Case |
|---------------|----------|----------|
| `0` | Fresh always | Price monitoring, real-time data |
| `600000` | 10 minutes | Active development/debugging |
| `3600000` | 1 hour | Repeated analysis of same pages |
| `86400000` | 1 day | Documentation, stable content |
| `172800000` | 2 days (default) | General scraping |

---

## 11. Error Handling & Troubleshooting

### Common Issues & Fixes

| Problem | Cause | Solution |
|---------|-------|----------|
| Empty/minimal content | JS-rendered page (SPA) | Add `waitFor: 5000`, then try `/map` |
| Only navigation returned | Main content loads async | Increase `waitFor` to 10000ms |
| 429 Too Many Requests | Rate limit exceeded | Add `delay` between requests, reduce concurrency |
| 402 Payment Required | Credit limit reached | Check credit balance, upgrade plan |
| Timeout | Page too slow | Increase `timeout` (default 30s, max 120s) |
| Wrong page content | Redirect | Check `metadata.sourceURL` vs requested URL |
| Missing structured data | Schema mismatch | Verify schema matches page content, add `prompt` |

### Timeout Configuration
```json
{
  "url": "https://slow-site.com",
  "formats": ["markdown"],
  "timeout": 120000,
  "waitFor": 10000
}
```

### Proxy Options (for Blocked Sites)
```json
{
  "url": "https://example.com",
  "proxy": "stealth",
  "formats": ["markdown"]
}
```

| Proxy | Description |
|-------|-------------|
| `basic` | Default, standard proxy |
| `stealth` | Anti-bot evasion |
| `enhanced` | Premium residential proxies |
| `auto` | Automatic selection based on site |

---

## 12. Cost Optimization

### Credit Usage by Endpoint

| Endpoint | Cost | Predictability |
|----------|------|----------------|
| `/scrape` | 1 credit/page | Fixed |
| `/scrape` (JSON mode) | 1 credit/page | Fixed |
| `/map` | 1 credit | Fixed |
| `/crawl` | 1 credit/page crawled | Proportional to pages |
| `/batch/scrape` | 1 credit/URL | Fixed |
| `/extract` | Token-based (1 credit = 15 tokens) | Variable |
| `/agent` | Dynamic (complexity-based) | Variable |

### Cost Reduction Strategies

1. **Use `/scrape` over `/agent`** when you know the URL — 1 credit vs ~15 credits
2. **Use `/map` first** to find exact URLs, then `/scrape` — avoids expensive crawls
3. **Set strict `limit`** on crawls — don't crawl 10,000 pages when you need 50
4. **Use `maxAge` caching** — cached responses are cheaper
5. **Use `onlyMainContent: true`** — reduces token usage in JSON extraction
6. **Use `spark-1-mini`** over `spark-1-pro` for agent tasks — 60% cheaper
7. **Set `maxCredits`** on agent runs to cap spend
8. **Use `excludePaths`** on crawls to skip irrelevant sections (admin, tags, archives)
9. **Batch scrape known URLs** instead of crawling — no wasted pages

### Cost Comparison Example

**Task**: Extract pricing from 5 competitor websites.

| Approach | Method | Credits |
|----------|--------|---------|
| Manual + Scrape | Find URLs yourself, scrape 5 pages | ~5 |
| Map + Scrape | Map each site, scrape pricing page | ~10 |
| Crawl each site | Crawl with limit=50 each | ~250 |
| Agent | "Find pricing for these 5 competitors" | ~15-30 |

Best approach: **Map + Scrape** (10 credits, full control).

---

## 13. MCP Server Usage (Claude Code)

When using Firecrawl via the Claude Code MCP server, the tools map to endpoints:

| MCP Tool | Endpoint | Best For |
|----------|----------|----------|
| `firecrawl_scrape` | `/scrape` | Single page content or JSON extraction |
| `firecrawl_map` | `/map` | URL discovery and site structure |
| `firecrawl_crawl` | `/crawl` | Multi-page content extraction |
| `firecrawl_search` | `/search` | Web search with optional scraping |
| `firecrawl_extract` | `/extract` | Multi-URL structured extraction |
| `firecrawl_agent` | `/agent` | Autonomous research |
| `firecrawl_agent_status` | `/agent/:id` | Poll agent results |

### MCP-Specific Tips

1. **Prefer `firecrawl_scrape` with JSON format** for data extraction — use `formats: [{"type": "json", "prompt": "...", "schema": {...}}]`
2. **Use `firecrawl_search` without `scrapeOptions`** first, then scrape relevant results — avoids timeouts
3. **Use `firecrawl_map` with `search`** when scrape returns empty content
4. **Poll `firecrawl_agent_status` every 15-30s** for at least 2-3 minutes
5. **Set `scrapeOptions.limit` to 5 or lower** in search to avoid timeouts

### MCP Scrape with JSON Extraction
```json
{
  "url": "https://example.com/pricing",
  "formats": [{
    "type": "json",
    "prompt": "Extract all pricing tiers",
    "schema": {
      "type": "object",
      "properties": {
        "tiers": {
          "type": "array",
          "items": {
            "type": "object",
            "properties": {
              "name": {"type": "string"},
              "price": {"type": "string"},
              "features": {"type": "array", "items": {"type": "string"}}
            }
          }
        }
      }
    }
  }]
}
```

### MCP Optimal Workflow: Search + Scrape
```
Step 1: firecrawl_search(query="topic", limit=5)  -- no formats
Step 2: firecrawl_scrape(url=best_result_url, formats=[...])  -- targeted
```

---

## 14. Browser Sandbox (Persistent Sessions)

Cloud-hosted, fully managed Chromium instances accessible via CDP (Chrome DevTools Protocol). Each session runs in an isolated, disposable sandbox — no local Chromium install, no driver compatibility issues.

### Best Practices

- **Use Browser when you need multi-step interaction** — login flows, form fills, pagination, click-through workflows
- **Use `/scrape` for simple page reads** — Browser is overkill (and more expensive) for single-page extraction
- **Prefer `agent-browser` bash commands** over raw Playwright code — simpler for AI agents, auto-connects to session
- **Use `snapshot` to get element refs** — returns accessibility tree with `@ref` IDs for clicking/typing
- **Set `activityTtl`** to auto-close idle sessions and avoid wasted credits
- **Always close sessions** when done — don't rely on TTL expiry alone
- **Use Live View URL** for debugging — every session returns an embeddable `liveViewUrl`
- **Max 20 concurrent sessions** across all plans

### Session Lifecycle (3 Steps)

```python
from firecrawl import Firecrawl

app = Firecrawl(api_key="fc-YOUR-API-KEY")

# 1. Create session
session = app.browser(ttl=120, activity_ttl=60)
print(session.id)         # session ID
print(session.cdp_url)    # wss://cdp-proxy.firecrawl.dev/cdp/...
print(session.live_view_url)  # https://liveview.firecrawl.dev/...

# 2. Execute code (Python with Playwright)
result = app.browser_execute(session.id, {
    "code": '''
        await page.goto("https://example.com")
        title = await page.title()
        print(title)
    ''',
    "language": "python"
})
print(result.result)

# 3. Close session
app.delete_browser(session.id)
```

### agent-browser Commands (Recommended for AI Agents)

Pre-installed in every sandbox. Simple bash commands instead of Playwright code:

```bash
# Navigation
agent-browser open <url>              # Navigate to URL
agent-browser get url                 # Get current URL
agent-browser get title               # Get page title

# Inspection
agent-browser snapshot                # Full accessibility tree with @ref IDs
agent-browser snapshot -i -c          # Interactive elements only, compact
agent-browser screenshot [path]       # Capture current page state
agent-browser get text @e1            # Get text content of element

# Interaction
agent-browser click @e5               # Click element by ref
agent-browser type @e3 "text"         # Type into element (appends)
agent-browser fill @e3 "text"         # Clear and fill element
agent-browser scroll down             # Scroll page
agent-browser wait 2000               # Wait 2 seconds

# Data extraction
agent-browser scrape                  # Scrape current page state
```

### MCP Server Usage

```json
// 1. Create session
{
  "name": "firecrawl_browser_create",
  "arguments": { "ttl": 120, "activityTtl": 60 }
}

// 2. Navigate with agent-browser (bash mode — default)
{
  "name": "firecrawl_browser_execute",
  "arguments": {
    "sessionId": "SESSION_ID",
    "code": "agent-browser open https://example.com",
    "language": "bash"
  }
}

// 3. Get element refs via snapshot
{
  "name": "firecrawl_browser_execute",
  "arguments": {
    "sessionId": "SESSION_ID",
    "code": "agent-browser snapshot -i -c",
    "language": "bash"
  }
}

// 4. Interact using refs from snapshot
{
  "name": "firecrawl_browser_execute",
  "arguments": {
    "sessionId": "SESSION_ID",
    "code": "agent-browser click @e5",
    "language": "bash"
  }
}

// 5. Close session
{
  "name": "firecrawl_browser_delete",
  "arguments": { "sessionId": "SESSION_ID" }
}
```

### Connecting via CDP (Full Playwright Control)

When you need full local control, connect your own Playwright instance:

```python
from firecrawl import Firecrawl
from playwright.async_api import async_playwright

app = Firecrawl(api_key="fc-YOUR-API-KEY")
session = app.browser()

async with async_playwright() as p:
    browser = await p.chromium.connect_over_cdp(session.cdp_url)
    context = browser.contexts[0]
    page = context.pages[0] if context.pages else await context.new_page()

    await page.goto("https://example.com")
    print(await page.title())

    await browser.close()

app.delete_browser(session.id)
```

### CLI Usage

```bash
# Launch session
firecrawl browser launch-session --ttl 600 --stream

# Execute commands (agent-browser is auto-prefixed)
firecrawl browser execute "open https://example.com"
firecrawl browser execute "snapshot"
firecrawl browser execute "click @e5"
firecrawl browser execute "scrape"

# Execute Playwright Python
firecrawl browser execute --python 'await page.goto("https://example.com")
print(await page.title())'

# Execute Playwright JavaScript
firecrawl browser execute --node 'await page.goto("https://example.com"); console.log(await page.title());'

# List / close
firecrawl browser list
firecrawl browser close
```

### TTL Configuration

| Parameter | Default | Range | Description |
|-----------|---------|-------|-------------|
| `ttl` | 300s (5 min) | 30–3600s | Maximum session lifetime |
| `activityTtl` | 120s (2 min) | 10–3600s | Auto-close after inactivity |

### Pricing & Limits

| Metric | Value |
|--------|-------|
| Cost | **2 credits per browser minute** |
| Free tier | 5 hours free usage |
| Max concurrent sessions | 20 (all plans) |

### When to Use Browser vs Other Tools

| Signal | Use Browser | Use Scrape | Use Agent |
|--------|------------|------------|-----------|
| Need login/auth? | Yes | No (unless via actions) | No |
| Multi-step clicks? | Yes | No | No |
| Fill forms? | Yes | Limited (actions) | No |
| Parallel isolated sessions? | Yes | N/A | N/A |
| Simple page read? | No — use scrape | Yes | No |
| Don't know the URL? | No — use agent | No | Yes |
| Budget-sensitive? | No (2 credits/min) | Yes (1 credit) | No (dynamic) |

### Common Patterns

#### Login → Navigate → Extract
```bash
agent-browser open https://app.example.com/login
agent-browser snapshot -i -c
agent-browser fill @e3 "user@example.com"
agent-browser fill @e5 "password123"
agent-browser click @e7
agent-browser wait 2000
agent-browser open https://app.example.com/dashboard
agent-browser scrape
```

#### Paginated Data Collection
```bash
agent-browser open https://example.com/results?page=1
agent-browser scrape
agent-browser click @e12   # "Next" button ref from snapshot
agent-browser wait 1000
agent-browser scrape
```

#### Visual Verification
```bash
agent-browser open https://example.com/published-article
agent-browser screenshot /tmp/verification.png
agent-browser snapshot
```

---

## 15. LangChain Agent Integration

Patterns for using Firecrawl tools inside LangChain/LangGraph agents with `ChatBedrockConverse`.

### Best Practices

- **Wrap with `StructuredTool.from_function()`** — never add `@tool` decorators to Firecrawl SDK call sites
- **Use runtime-bound closures** for Browser Sandbox tools — session ID is unknown at import time
- **Apply `strip_tool_inputs()` + `truncate_tool_result()`** wrappers on all Firecrawl tools
- **Truncate browser output aggressively** — `snapshot` and `scrape` can produce 10K+ chars; cap at 15K
- **Always clean up browser sessions in `finally` blocks** — same discipline as `PlaywrightVerifier.close()`
- **Set token budgets** — Firecrawl tools return verbose output; budget 100K–250K tokens per agent run
- **Use `create_react_agent`** from `langgraph.prebuilt` — not `AgentExecutor` (deprecated pattern)

### Static Tools (Scrape, Search, Map, Crawl)

For stateless Firecrawl endpoints, wrap once at module level in a centralized `langchain_tools.py`:

```python
# langchain_tools.py
from langchain_core.tools import StructuredTool
from .agent_utils import strip_tool_inputs, truncate_tool_result

from .tools.firecrawl_search_tool import search_web as _search_web
from .tools.firecrawl_scrape_tool import scrape_competitor as _scrape_competitor
from .tools.firecrawl_map_tool import map_site as _map_site

def _wrap(func):
    """Apply standard input stripping + output truncation."""
    return truncate_tool_result(strip_tool_inputs(func))

search_web = StructuredTool.from_function(
    func=_wrap(_search_web),
    name="search_web",
    description="Search the web for a keyword using Firecrawl. Returns titles, URLs, and snippets.",
)

scrape_competitor = StructuredTool.from_function(
    func=_wrap(_scrape_competitor),
    name="scrape_competitor",
    description="Scrape a competitor URL and return markdown content.",
)

map_site = StructuredTool.from_function(
    func=_wrap(_map_site),
    name="map_site",
    description="Discover all URLs on a website. Optionally filter by search query.",
)

# Group tools by agent
CONTENT_TOOLS = [search_web, scrape_competitor, ...]
PUBLISHER_TOOL_GROUPS = {
    "audit": [..., map_site],
}
```

**Why this pattern:**
- Tool source files stay unmodified — internal callers import functions directly
- `strip_tool_inputs()` cleans trailing whitespace from Claude string params
- `truncate_tool_result()` caps dict outputs at 30K chars (JSON-serialized)
- Tool descriptions are explicit (not auto-generated from docstrings)

### Dynamic Tools (Browser Sandbox — Session-Bound)

Browser tools require a live session ID. Create them at runtime as closures:

```python
from firecrawl import Firecrawl
from langchain_core.tools import StructuredTool

def create_browser_tools(firecrawl_api_key: str, ttl: int = 300):
    """Create browser tools bound to a live Firecrawl session."""
    app = Firecrawl(api_key=firecrawl_api_key)
    session = app.browser(ttl=ttl, activity_ttl=120)
    session_id = session.id

    # Closures capture session_id
    def browser_navigate(url: str) -> str:
        """Navigate to a URL."""
        r = app.browser_execute(session_id, {
            "code": f"agent-browser open {url}", "language": "bash"
        })
        return r.get("result", "Done")

    def browser_snapshot() -> str:
        """Get interactive elements with @ref IDs."""
        r = app.browser_execute(session_id, {
            "code": "agent-browser snapshot -i -c", "language": "bash"
        })
        return r.get("result", "")

    def browser_click(element_ref: str) -> str:
        """Click element by @ref (e.g., '@e5')."""
        r = app.browser_execute(session_id, {
            "code": f"agent-browser click {element_ref}", "language": "bash"
        })
        return r.get("result", "Done")

    def browser_type(element_ref: str, text: str) -> str:
        """Clear and type text into element by @ref."""
        r = app.browser_execute(session_id, {
            "code": f'agent-browser fill {element_ref} "{text}"', "language": "bash"
        })
        return r.get("result", "Done")

    def browser_scrape() -> str:
        """Extract current page content as text."""
        r = app.browser_execute(session_id, {
            "code": "agent-browser scrape", "language": "bash"
        })
        return r.get("result", "")

    DESCS = {
        "browser_navigate": "Navigate the browser to a URL.",
        "browser_snapshot": "Get interactive elements with @ref IDs for clicking/typing.",
        "browser_click": "Click an element by @ref ID from snapshot (e.g., '@e5').",
        "browser_type": "Clear and type text into an element by @ref ID.",
        "browser_scrape": "Extract the current page content as text.",
    }
    fns = {
        "browser_navigate": browser_navigate,
        "browser_snapshot": browser_snapshot,
        "browser_click": browser_click,
        "browser_type": browser_type,
        "browser_scrape": browser_scrape,
    }

    tools = [
        StructuredTool.from_function(func=fn, name=name, description=DESCS[name])
        for name, fn in fns.items()
    ]
    return tools, session_id, app  # Caller cleans up session

### Agent Factory with create_react_agent

```python
from langgraph.prebuilt import create_react_agent
from langchain_core.messages import SystemMessage, HumanMessage
from langchain_aws import ChatBedrockConverse
from botocore.config import Config

def create_bedrock_llm(model_id=None, temperature=0.7, max_tokens=16384):
    return ChatBedrockConverse(
        model=model_id or "global.anthropic.claude-sonnet-4-5-20250929-v1:0",
        region_name="us-east-1",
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

# Static tools — scrape/search/map agent
llm = create_bedrock_llm()
agent = create_react_agent(
    model=llm,
    tools=CONTENT_TOOLS,
    prompt=SystemMessage(content="You are an SEO research agent..."),
)
result = agent.invoke(
    {"messages": [HumanMessage(content="Research competitors for 'cloud hosting'")]},
    config={"recursion_limit": 42, "callbacks": [token_cb, progress_cb]},
)

# Dynamic tools — browser agent
browser_tools, session_id, fc_app = create_browser_tools(api_key)
try:
    agent = create_react_agent(
        model=llm,
        tools=browser_tools,
        prompt=SystemMessage(content="You are a browser automation agent..."),
    )
    result = agent.invoke(
        {"messages": [HumanMessage(content="Log in and extract dashboard data")]},
        config={"recursion_limit": 42, "callbacks": [token_cb, progress_cb]},
    )
finally:
    fc_app.delete_browser(session_id)
```

**Key config:**
- `recursion_limit = MAX_TURNS * 2 + 2` — LangGraph counts 2 steps per tool turn (LLM call + tool exec)
- `callbacks` list includes `TokenBudgetCallback` (cost control) and `DynamoDBProgressCallback` (real-time tracking)
- `token-efficient-tools` beta reduces token usage for tool definitions (~15% savings)

### Token Budget Enforcement

```python
from langchain_core.callbacks import BaseCallbackHandler

class TokenBudgetExceeded(Exception):
    pass

class TokenBudgetCallback(BaseCallbackHandler):
    def __init__(self, max_tokens: int = 200_000):
        self.max_tokens = max_tokens
        self.cumulative_tokens = 0

    def on_llm_end(self, response, **kwargs):
        usage = response.llm_output.get("usage", {})
        self.cumulative_tokens += usage.get("input_tokens", 0) + usage.get("output_tokens", 0)
        if self.cumulative_tokens > self.max_tokens:
            raise TokenBudgetExceeded(
                f"Budget exceeded: {self.cumulative_tokens:,} / {self.max_tokens:,}"
            )
```

**Recommended budgets by tool type:**

| Agent Configuration | Token Budget | Rationale |
|---|---|---|
| Static tools only (search, scrape, map) | 200,000 | Content generation + multi-turn research |
| Browser tools only | 100,000 | Snapshots are verbose but turns are fewer |
| Static + browser mixed | 250,000 | Browser adds ~50K overhead |

### Progress Tracking with DynamoDBProgressCallback

Browser tool calls are tracked automatically — no changes needed:

```python
from langchain_core.callbacks import BaseCallbackHandler

class DynamoDBProgressCallback(BaseCallbackHandler):
    def __init__(self, table, job_id, ws_endpoint=None, ws_connections_table=None):
        self.table = table
        self.job_id = job_id
        self._turn = 0

    def on_tool_start(self, serialized, input_str, **kwargs):
        self._append_event({
            "type": "tool_start",
            "turn": self._turn,
            "tool": serialized.get("name", "unknown"),
        })

    def on_tool_end(self, output, **kwargs):
        self._append_event({
            "type": "tool_end",
            "turn": self._turn,
            "chars": len(str(output)),
        })

    def on_llm_end(self, response, **kwargs):
        self._turn += 1
        self._append_event({"type": "turn_complete", "turn": self._turn})

    def _append_event(self, event):
        self.table.update_item(
            Key={"job_id": self.job_id},
            UpdateExpression="SET progress = list_append(if_not_exists(progress, :e), :v)",
            ExpressionAttributeValues={":v": [event], ":e": []},
        )
        self._broadcast(event)  # WebSocket push (best-effort, never crashes)
```

**Example browser session event stream:**
```
tool_start:  browser_navigate  (turn 1)
tool_end:    browser_navigate  chars=35
tool_start:  browser_snapshot  (turn 1)
tool_end:    browser_snapshot  chars=8200
turn_complete: turn 1
tool_start:  browser_click     (turn 2)
tool_end:    browser_click     chars=12
tool_start:  browser_scrape    (turn 2)
tool_end:    browser_scrape    chars=14800
turn_complete: turn 2
```

### Handler Pattern (Lambda Integration)

Complete handler with session lifecycle management:

```python
def _handle_browser_task(event: dict) -> dict:
    job_id = event["job_id"]
    table = dynamodb.Table(JOBS_TABLE)
    _update_status(table, job_id, "processing", expected_status="pending")

    token_cb = TokenBudgetCallback(max_tokens=100_000)
    progress_cb = DynamoDBProgressCallback(
        table=table, job_id=job_id,
        ws_endpoint=os.environ.get("WS_API_ENDPOINT"),
        ws_connections_table=ws_table,
    )

    session_id = None
    fc_app = None
    try:
        browser_tools, session_id, fc_app = create_browser_tools(
            firecrawl_api_key=_get_secret("FIRECRAWL_API_KEY"),
        )
        llm = create_bedrock_llm()
        agent = create_react_agent(
            model=llm, tools=browser_tools,
            prompt=SystemMessage(content=BROWSER_SYSTEM_PROMPT),
        )
        result = agent.invoke(
            {"messages": [HumanMessage(content=event["prompt"])]},
            config={
                "recursion_limit": MAX_TURNS * 2 + 2,
                "callbacks": [token_cb, progress_cb],
            },
        )
        response = extract_response_text(result)
        _update_status(table, job_id, "completed")
        return {"job_id": job_id, "status": "completed", "response": response}

    except TokenBudgetExceeded:
        _update_status(table, job_id, "completed")
        return {"job_id": job_id, "status": "completed", "response": "Budget exhausted"}
    except Exception as e:
        _update_status(table, job_id, "failed")
        return {"job_id": job_id, "status": "failed", "error": str(e)}
    finally:
        if fc_app and session_id:
            try:
                fc_app.delete_browser(session_id)
            except Exception:
                logger.warning("Failed to cleanup session %s", session_id)
```

**Key patterns:**
- `try/finally` guarantees browser session cleanup (mirrors `_verifier_context()` pattern)
- `expected_status="pending"` prevents duplicate processing (conditional DynamoDB update)
- `TokenBudgetExceeded` is caught — agent completes gracefully, not as failure
- Generic exceptions set job to `"failed"` with error message

### Mixing Static + Browser Tools

Pass browser tools as extras to an existing agent factory:

```python
# content_agent.py — existing factory supports extra_tools
def create_content_agent(system_prompt=None, extra_tools=None):
    llm = create_bedrock_llm()
    tools = list(CONTENT_TOOLS) + (extra_tools or [])
    return create_react_agent(
        model=llm, tools=tools,
        prompt=SystemMessage(content=system_prompt or SYSTEM_PROMPT),
    )

# Handler — inject browser tools when requested
session_id = None
fc_app = None
try:
    if event.get("enable_browser"):
        browser_tools, session_id, fc_app = create_browser_tools(api_key)
        agent = create_content_agent(extra_tools=browser_tools)
    else:
        agent = create_content_agent()

    result = agent.invoke(...)
finally:
    if fc_app and session_id:
        fc_app.delete_browser(session_id)
```

### Tool Output Truncation for Browser Tools

Browser `snapshot` and `scrape` produce verbose output. Apply stricter limits:

```python
def truncate_tool_result(func, max_chars=30_000):
    """Truncate tool output to max_chars. Default 30K for standard tools."""
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        result = func(*args, **kwargs)
        if isinstance(result, dict):
            text = json.dumps(result, default=str)
        else:
            text = str(result)
        if len(text) > max_chars:
            return text[:max_chars] + f"\n... [truncated at {max_chars:,} chars]"
        return result
    return wrapper

# Standard Firecrawl tools — 30K limit (default)
search_web = StructuredTool.from_function(func=_wrap(_search_web), ...)

# Browser tools — 15K limit (snapshot/scrape are verbose)
def _wrap_browser(func):
    return truncate_tool_result(strip_tool_inputs(func), max_chars=15_000)
```

### Decision: When to Use Which Pattern

| Scenario | Pattern | Example |
|----------|---------|---------|
| Scrape/search/map (stateless) | Static tools in `langchain_tools.py` | `search_web`, `scrape_competitor` |
| Browser session (stateful) | Runtime-bound closures | `browser_navigate`, `browser_click` |
| Existing agent + optional browser | `extra_tools` parameter | ContentAgent with `enable_browser` flag |
| WordPress + Playwright (local) | Runtime-bound closures in Docker Lambda | RankMathOptimizer |

---

## Quick Reference Card

```
KNOW THE URL?
  YES + Single page  --> /scrape (1 credit, sync)
  YES + Multiple     --> /batch/scrape (1 credit/URL, async)
  NO  + Know the site --> /map + /scrape (2 credits, fast)
  NO  + Don't know   --> /agent (dynamic, async)

NEED INTERACTION?
  Login/auth flow    --> /browser (persistent session)
  Multi-step clicks  --> /browser
  Form fills         --> /browser (or /scrape actions for simple cases)
  Pagination         --> /browser

NEED FULL SITE?
  Good sitemap       --> /crawl with sitemap: "only"
  Need link following --> /crawl with maxDiscoveryDepth
  Just need URLs     --> /map

PAGE EMPTY?
  Step 1: waitFor: 5000
  Step 2: Try different URL
  Step 3: /map with search
  Step 4: /browser (interactive SPA)
  Step 5: /agent (last resort)

FORMAT CHOICE:
  Read content     --> markdown
  Extract data     --> json (with schema)
  Debug rendering  --> screenshot
  Get all links    --> links

BROWSER SESSION:
  Create   --> firecrawl_browser_create (returns session ID + CDP URL)
  Interact --> firecrawl_browser_execute (bash/python/node)
  Inspect  --> agent-browser snapshot -i -c (get @ref IDs)
  Close    --> firecrawl_browser_delete (always cleanup)

LANGCHAIN INTEGRATION:
  Stateless tools  --> StructuredTool.from_function() in langchain_tools.py
  Session tools    --> Runtime-bound closures (create_browser_tools())
  Agent factory    --> create_react_agent(model, tools, prompt=SystemMessage(...))
  Recursion limit  --> MAX_TURNS * 2 + 2 (LangGraph counts 2 steps per turn)
  Token control    --> TokenBudgetCallback (100K–250K per run)
  Progress         --> DynamoDBProgressCallback (auto-tracks all tool calls)
  Cleanup          --> try/finally with fc_app.delete_browser(session_id)
  Truncation       --> 30K default, 15K for browser tools (snapshot/scrape verbose)
```
