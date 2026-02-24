---
name: firecrawl
description: >-
  Firecrawl API integration patterns including scraping, searching, browser
  sandbox, and retry strategies. Use when working with web scraping, competitor
  analysis, or Firecrawl SDK operations.
---

# Firecrawl Integration Skill

## Instructions

When users work with Firecrawl for web scraping, search, or browser automation:

1. Reference FIRECRAWL-BEST-PRACTICES.md for detailed endpoint documentation
2. Use the shared `firecrawl_client.py` for SDK initialization
3. Apply `@retry_with_backoff(exceptions=RETRYABLE_ERRORS)` on all API calls
4. Use `wait_for=5000` for JS-heavy pages

## SDK Setup

```python
# SDK: firecrawl-py>=4.0.0 (V2 API)
from firecrawl import Firecrawl

# Shared client from firecrawl_client.py
from seo_agent.agents.tools.firecrawl_client import get_firecrawl_client
```

## Core Operations

### Scrape a Page
```python
result = client.scrape(
    url="https://example.com",
    wait_for=5000,  # Wait for JS rendering
    formats=["markdown", "html"],
    only_main_content=True
)
```

### Search the Web
```python
results = client.search(
    query="keyword research tools 2026",
    limit=10
)
```

### Browser Sandbox (Cloud Chromium)
Persistent cloud browser sessions via CDP for complex interactions:
- Login flows, cookie-gated content
- Multi-step form submission
- Screenshot capture
- See FIRECRAWL-BEST-PRACTICES.md sections 14-15

## Retry Pattern

```python
from seo_agent.utils.retry import retry_with_backoff

RETRYABLE_ERRORS = (
    ConnectionError,
    TimeoutError,
    # Firecrawl-specific rate limit errors
)

@retry_with_backoff(exceptions=RETRYABLE_ERRORS)
def scrape_page(url: str) -> dict:
    return client.scrape(url=url, wait_for=5000)
```

## Mock Pattern for Testing

```python
# CORRECT mock path — patch at the client module level
@patch("seo_agent.agents.tools.firecrawl_client.Firecrawl")
def test_scrape(mock_firecrawl):
    mock_client = mock_firecrawl.return_value
    mock_client.scrape.return_value = {"markdown": "# Test"}
    # ... test code
```

## Context: Why Firecrawl?

Replaced Semrush ($99/mo) + SerpAPI ($50/mo) with Firecrawl Cloud API.
Single service for scraping, searching, and browser automation.

## Key Files

| File | Purpose |
|------|---------|
| `seo_agent/agents/tools/firecrawl_client.py` | Shared SDK client initialization |
| `seo_agent/agents/tools/firecrawl_scrape_tool.py` | Scrape tool (agent-callable) |
| `seo_agent/agents/tools/firecrawl_search_tool.py` | Search tool (agent-callable) |
| `FIRECRAWL-BEST-PRACTICES.md` | Full API reference and patterns |

## Debugging

### Rate Limiting (429)
- Retry with exponential backoff (already configured)
- Check Firecrawl dashboard for usage limits
- Consider reducing concurrent requests

### Scrape Returns Empty Content
- Increase `wait_for` timeout (default 5000ms may be insufficient)
- Check if page requires browser sandbox for JS rendering
- Verify URL is accessible (not behind auth/CAPTCHA)

### Mock Not Working in Tests
- Ensure patch path matches import path in the module under test
- Use `@patch("seo_agent.agents.tools.firecrawl_client.Firecrawl")`
  NOT `@patch("firecrawl.Firecrawl")`
