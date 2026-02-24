---
name: content-pipeline
description: >-
  Content agent pipeline operations including article creation, enhancement,
  and optimization. Use when working with the content generation workflow,
  Bedrock Converse API agent loop, or content quality scoring.
---

# Content Pipeline Skill

## Instructions

When users work with content generation, article workflows, or the content agent:

1. Reference the Content Agent handler flow and tool descriptions
2. Follow the LangChain agent architecture patterns (create_react_agent + LangGraph)
3. Ensure tool source files remain framework-agnostic (no LangChain imports)
4. Monitor token budgets and handle TokenBudgetExceeded gracefully

## Pipeline Flow

```
Input (keyword, tone, word_target)
  |
  v
_validate_event() -> _generate_job_id()
  |
  v
_update_job_status("processing") [update_item, expected_status="pending"]
  |
  v
create_react_agent(ChatBedrockConverse, tools, callbacks)
  |
  v
Agent Loop (Bedrock Converse API):
  - Research via Firecrawl (scrape, search)
  - Analyze competitors
  - Generate article sections
  - Save artifact to S3
  |
  v
extract_response_text() -> Summary (~130 words)
  |
  v
_update_job_status("completed")
```

## Job Types

| Type | Description | Trigger |
|------|-------------|---------|
| `create` | New article from keyword | Default |
| `enhance` | Improve existing article | `job_type: "enhance"` |
| `optimize` | Target 85+ SEO score | `job_type: "optimize"` |

## Agent Configuration

```python
# Model: global.anthropic.claude-sonnet-4-5-20250929-v1:0
# LLM Factory: create_bedrock_llm() from agent_utils.py
#   - 300s read timeout, 10 adaptive retries
#   - Uses BEDROCK_RUNTIME_REGION env var
# Token budget: 200k (default), raises TokenBudgetExceeded
# Recursion limit: MAX_TURNS * 2 + 2
```

## Available Tools

| Tool | Source File | Description |
|------|------------|-------------|
| `firecrawl_scrape` | `firecrawl_scrape_tool.py` | Scrape web pages via Firecrawl |
| `firecrawl_search` | `firecrawl_search_tool.py` | Search the web via Firecrawl |
| `save_artifact` | `storage_tool.py` | Save article to S3 |
| `analyze_seo` | `seo_validator_tool.py` | Score content for SEO quality |

## Key Patterns

### Tool Source Files Must NOT Import LangChain
```
WRONG: from langchain.tools import tool  (in agents/tools/*.py)
RIGHT: Wrapping happens in langchain_tools.py via StructuredTool.from_function()
```

### Token Budget Handling
```python
# TokenBudgetExceeded must be caught BEFORE generic Exception
try:
    result = agent.invoke(...)
except TokenBudgetExceeded:
    # Graceful failure - save partial results
    _update_job_status(job_id, "completed", result="partial")
except Exception as e:
    _update_job_status(job_id, "failed", error=type(e).__name__)
```

### Duplicate Detection
Pre-flight S3 check by keyword. Returns `skipped` if found.
Bypass with `force: true` in event payload.

### strip_tool_inputs() / truncate_tool_result()
Wrappers that clean tool I/O — Claude 4.5 adds trailing newlines to tool inputs.
Always apply these wrappers when creating tools.

## Debugging

### Agent Stuck in Loop
- Check token budget callback — may be silently exceeding limit
- Verify recursion_limit formula: `MAX_TURNS * 2 + 2`
- Check tool error responses — agent may retry on unclear errors

### Article Not Saved
- Verify `save_artifact` tool is in tool list
- Check S3 bucket permissions in CDK stack
- Validate S3 key prefix (`articles/`) and `..` rejection
