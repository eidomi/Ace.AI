# Amazon Bedrock Patterns for Claude

Quick reference for Claude API usage via Amazon Bedrock in this project.

## Available APIs

| API | Use Case | Our Usage |
|-----|----------|-----------|
| **InvokeModel** | Single inference, full control | Extraction and generation (MCPPensionLambda) |
| **Converse** | Multi-turn, tool use, caching | SEO Content Agent agentic loop |
| **Retrieve** | Knowledge Base vector search | SEO KB RAG (no model, agent synthesizes) |
| **ApplyGuardrail** | Content safety/compliance | `guardrail_client.py` |
| **ConverseStream** | Streaming responses | Not used (Lambda batch processing) |

---

## Model IDs & Inference Profiles

### Naming Convention

| Prefix | Routing | Pricing | Supports |
|--------|---------|---------|----------|
| `anthropic.` | Same-region only | Base | InvokeModel only |
| `us.` | US regions | Base + 10% surcharge | InvokeModel + Converse |
| `eu.` | EU regions | Base + 10% surcharge | InvokeModel + Converse |
| **`global.`** | **All commercial regions** | **Base (no surcharge)** | **Converse only** |

**Rule**: Use `global.` for Converse API workloads. Use `anthropic.` for InvokeModel in same-region.

### Current Model IDs

| Model | Direct (InvokeModel) | Global (Converse) |
|-------|---------------------|-------------------|
| Claude Sonnet 4.5 (Sep) | `anthropic.claude-sonnet-4-5-20250929-v1:0` | `global.anthropic.claude-sonnet-4-5-20250929-v1:0` |
| Claude Sonnet 4 | `anthropic.claude-sonnet-4-20250514-v1:0` | `global.anthropic.claude-sonnet-4-20250514-v1:0` |
| Claude 3 Haiku | `anthropic.claude-3-haiku-20240307-v1:0` | — |
| Nova Pro | `amazon.nova-pro-v1:0` | — |

**Important**: Inference profile IDs (prefixed) do NOT work with `invoke_model`. They work with `converse` only. KB `modelArn` also does not support inference profiles — use `retrieve` instead of `retrieve_and_generate`.

---

## Files Using Bedrock

### MCPPensionLambda (InvokeModel)

| File | Purpose | Model | Timeout |
|------|---------|-------|---------|
| `ai_insights.py` | Sales pitch generation | Claude Sonnet 4 | 25s |
| `market_data_service.py` | Market rates lookup | Claude Sonnet 4 | 25s |
| `disclosure_extractor.py` | PDF rate extraction | Global Sonnet 4.5 | 90s |
| `health_pdf_extractor.py` | Health PDF extraction | Global Sonnet 4.5 | 60s |
| `coverage_extractor.py` | Coverage details extraction | Claude Sonnet 4 | 120s |
| `copy_policy/parser.py` | Portal policy parsing | Claude Sonnet 4.5 | 60s |
| `guardrail_client.py` | Regulatory compliance | Guardrails API | 10s |
| `supermarker_scraper.py` | Web scraping/parsing | EU Claude Sonnet 4 | 30s |

### SEO Content Agent (Converse API)

| File | Purpose | Model | Timeout |
|------|---------|-------|---------|
| `content_agent.py` | Agentic tool-use loop (20 turns) | Global Sonnet 4.5 | 300s/turn |
| `content_tool.py` | Section content generation | Global Sonnet 4.5 | default |
| `rag_tool.py` | KB vector search (retrieve only) | — (no model) | default |

---

## Converse API (Agentic Workloads)

The Converse API is the right choice for tool-use loops. It provides unified parameters, built-in token counting, and supports prompt caching.

### Basic Converse Call

```python
response = client.converse(
    modelId="global.anthropic.claude-sonnet-4-5-20250929-v1:0",
    messages=[{"role": "user", "content": [{"text": "Hello"}]}],
    system=[{"text": "You are helpful."}],
    inferenceConfig={
        "maxTokens": 200,
        "temperature": 0.7,
    },
)

text = response["output"]["message"]["content"][0]["text"]
tokens_used = response["usage"]["totalTokens"]
stop_reason = response["stopReason"]
```

### Prompt Caching (Converse)

Cache system prompt + tool definitions across turns. Saves ~85% latency and ~90% cost on cached prefix (turns 2+).

```python
# Add cachePoint after system prompt and after tool definitions
system_with_cache = [
    {"text": SYSTEM_PROMPT},
    {"cachePoint": {"type": "default"}},
]

tool_config_with_cache = {
    "tools": TOOL_CONFIG["tools"] + [{"cachePoint": {"type": "default"}}]
}

response = client.converse(
    modelId=model_id,
    messages=messages,
    system=system_with_cache,
    toolConfig=tool_config_with_cache,
    inferenceConfig={"temperature": 0.7, "maxTokens": 16384},
)
```

**When to cache**: Any multi-turn conversation where system prompt + tools are constant across turns.

### Token-Efficient Tool Use (Converse)

Reduces output tokens by 13-29% on tool-use responses. Pass via `additionalModelRequestFields`:

```python
response = client.converse(
    modelId=model_id,
    messages=messages,
    system=system_with_cache,
    toolConfig=tool_config_with_cache,
    inferenceConfig={"temperature": 0.7, "maxTokens": 16384},
    additionalModelRequestFields={
        "anthropic_beta": ["token-efficient-tools-2025-02-19"]
    },
)
```

### Adaptive Retry (botocore)

Rate-limit-aware exponential backoff with token bucket. Handles `ThrottlingException` and transient 5xx automatically.

```python
from botocore.config import Config

# For agentic loops (20 turns, each making a Bedrock call)
config = Config(
    read_timeout=300,
    connect_timeout=10,
    retries={"max_attempts": 10, "mode": "adaptive"},
)
client = boto3.client("bedrock-runtime", region_name="us-east-1", config=config)
```

| Retry Mode | Behavior | Use When |
|------------|----------|----------|
| `legacy` | Fixed backoff, basic retry | Simple single-call scripts |
| `standard` | Exponential backoff | Most production workloads |
| **`adaptive`** | **Token bucket + rate-limit aware** | **Agentic loops, high-throughput** |

### Converse Stop Reasons

Handle all possible stop reasons in the agentic loop:

| Stop Reason | Meaning | Action |
|-------------|---------|--------|
| `end_turn` | Model finished naturally | Return result |
| `tool_use` | Model wants to call tools | Process tool calls, continue |
| `max_tokens` | Hit output token limit | Prompt continuation |
| `refusal` | Safety policy triggered | Return gracefully, log warning |
| `model_context_window_exceeded` | Conversation too long | Return gracefully, log error |

```python
if stop_reason == "end_turn":
    return AgentResult(output_message)
elif stop_reason == "tool_use":
    tool_results = self._process_tool_calls(output_message)
    messages.append({"role": "user", "content": tool_results})
elif stop_reason == "max_tokens":
    messages.append({"role": "user", "content": [{"text": "Continue with the next tool call."}]})
elif stop_reason == "refusal":
    logger.warning("Model refused (safety policy)")
    return AgentResult(output_message)
elif stop_reason == "model_context_window_exceeded":
    logger.error("Context window exceeded")
    return AgentResult(output_message)
```

### Tool Input Sanitization

Claude 4.5 may include trailing whitespace/newlines in tool parameters. Strip before use:

```python
raw_input = tool_use.get("input", {})
tool_input = {
    k: v.strip() if isinstance(v, str) else v
    for k, v in raw_input.items()
}
```

---

## Tool-Use Prompt Engineering

### Problem: Model Writes Text Instead of Calling Tools

Claude may write long text responses instead of using tools, especially if the system prompt says "explain your reasoning before each tool call."

### Solution: XML-Tagged Tool-First Prompts

```python
SYSTEM_PROMPT = """You are an agent that uses tools in sequence.
You MUST use tools — never write content directly.

<workflow>
1. FIRST: Call search_tool with the query
2. Call process_tool on results
3. LAST: Call save_tool with final output
</workflow>

<rules>
- Your FIRST action must ALWAYS be a tool call — no text preamble
- NEVER write output in responses — use tools
- Keep text responses under 100 words
</rules>

<tools>
- search_tool: Find relevant data
- process_tool: Transform data
- save_tool: Save final result
</tools>"""
```

**Key patterns**:
- XML tags (`<workflow>`, `<rules>`, `<tools>`) improve Claude's parsing of structured instructions
- "FIRST action must ALWAYS be a tool call" forces tool use on turn 1
- "NEVER write content in responses" with explicit alternative (use tool X instead)
- "Keep text responses under 100 words" prevents token-filling verbose reasoning
- Remove "explain your reasoning before each tool call" (triggers text-only responses)

### User Prompt: Direct Tool-Call Directive

```python
# BAD — model interprets as "write analysis text"
"Begin by analyzing the keyword, then research competitors"

# GOOD — direct tool-call instruction
"Start by calling search_web with this keyword."
```

### max_tokens Continuation: Specific Directives

```python
# BAD — model resumes text-only approach
"Continue. Use tools to proceed."

# GOOD — points to next specific tool
"You hit the token limit. Call the next tool in the workflow. "
"If you haven't searched yet, call search_web. "
"If you have research, call generate_content. "
"If done, call save_artifact."
```

---

## Agent Response vs Artifact Architecture

### Critical Lesson (Learned in Production)

In agentic workflows with `save_artifact`-style tools:

| | Agent's Final Text Response | S3 Artifact (via tool) |
|-|---------------------------|----------------------|
| **Content** | Summary: "Article saved, 2,373 words" | Full 2,373-word article |
| **Word count** | ~50-150 words | 1,500-3,000+ words |
| **Role** | Conversation closure | Actual deliverable |

**Never validate word count on the agent's conversational response.** The real content is in S3 via `save_artifact`. Measuring the agent summary produces false negatives.

```python
# WRONG — measures agent summary (50-150 words), always fails
word_count = len(response_text.split())
if word_count < 1500:
    status = "failed"  # False negative!

# RIGHT — the article is in S3, agent response is just a summary
logger.info(f"Agent summary: {len(response_text.split())} words")
status = "completed"  # Actual article is in S3
```

---

## InvokeModel API (Single-Call Tasks)

### Parameter Reference

```python
{
    "anthropic_version": "bedrock-2023-05-31",  # Required
    "max_tokens": 200,                           # Required
    "messages": [{"role": "user", "content": "..."}],  # Required
    "temperature": 0.0,    # 0=deterministic, 1=creative
    "system": "...",       # System prompt
    "stop_sequences": []   # Stop generation triggers
}
```

### Recommended Settings by Task

| Task | temperature | max_tokens | system | Notes |
|------|-------------|------------|--------|-------|
| JSON extraction | 0.0 | 1000 | "Return valid JSON only" | + `stop_sequences: ["\n\n"]` |
| PDF extraction | — | 8192 | Task-specific | Document content blocks |
| Creative text | 0.7 | 200 | Role + constraints | Hebrew pitches |
| Classification | 0.0 | 500 | "Return only the category" | Deterministic |

### PDF Document Input

```python
body = json.dumps({
    "anthropic_version": "bedrock-2023-05-31",
    "max_tokens": 8192,
    "messages": [{
        "role": "user",
        "content": [
            {"type": "document", "source": {"type": "base64", "media_type": "application/pdf", "data": pdf_b64}},
            {"type": "text", "text": extraction_prompt}
        ]
    }]
})
```

**Limits**: 100 pages max, recommended <25 pages for best results

### Response Prefilling

```python
"messages": [
    {"role": "user", "content": "Return JSON with name and age"},
    {"role": "assistant", "content": "{"}  # Forces JSON start
]
```

---

## Model Fallback Pattern

```python
MODEL_ID = "global.anthropic.claude-sonnet-4-5-20250929-v1:0"
FALLBACK_MODEL_ID = "eu.amazon.nova-pro-v1:0"

try:
    response = client.invoke_model(modelId=MODEL_ID, body=body)
except ClientError as e:
    logger.warning(f"Primary model failed: {e}")
    response = client.invoke_model(modelId=FALLBACK_MODEL_ID, body=body)
```

---

## Timeout Configuration

| Task | read_timeout | retries | Mode | Rationale |
|------|-------------|---------|------|-----------|
| Guardrails check | 10s | 2 | standard | Fast validation |
| Sales pitch | 25s | 2 | standard | Short text gen |
| Web scraping | 30s | 2 | standard | HTML parsing |
| Health PDF | 60s | 2 | standard | Single-page PDFs |
| Disclosure PDF | 90s | 2 | standard | Multi-page PDFs |
| Coverage extraction | 120s | 2 | standard | Complex PDFs |
| **Agentic loop (Converse)** | **300s** | **10** | **adaptive** | **20-turn tool-use** |

---

## Error Handling

### Retryable Errors

| Error Code | Retry? | Notes |
|------------|--------|-------|
| `ThrottlingException` | Yes | Adaptive mode handles automatically |
| `ModelTimeoutException` | Yes | Increase read_timeout |
| `ServiceUnavailableException` | Yes | Transient |

### Non-Retryable Errors

| Error Code | Action |
|------------|--------|
| `AccessDeniedException` | Check IAM permissions |
| `ValidationException` | Fix request parameters |
| `ModelNotReadyException` | Model not available in region |

---

## Cost Optimization

### Token Estimation

| Content Type | Approximate Tokens |
|--------------|-------------------|
| 1 English word | ~1.3 tokens |
| 1 Hebrew word | ~2-3 tokens |
| 1 image | ~1,500 tokens |
| 1 PDF page | ~800-1,500 tokens |

### Optimization Techniques (Ranked by Impact)

| Technique | Savings | Where Used |
|-----------|---------|-----------|
| Prompt caching (`cachePoint`) | ~90% on cached prefix | `content_agent.py` |
| Token-efficient tools beta | ~13-29% output tokens | `content_agent.py` |
| `global.` prefix (vs `us.`) | 10% on all tokens | All Converse workloads |
| `temperature=0` for deterministic | Fewer retries | Extraction tasks |
| Appropriate `max_tokens` | No wasted allocation | All |
| Nova Pro fallback | Cheaper model | `bedrock_client.py` |

---

## Guardrails Integration

```python
from guardrail_client import apply_guardrail, GuardrailBlockedError

try:
    result = apply_guardrail(input_text=user_message, output_text=ai_response, source="pdf_generator")
    if result.allowed:
        return result.output_text
    else:
        return fallback_response
except GuardrailBlockedError as e:
    return f"לא ניתן לספק מידע זה: {e.topic}"
```

**Blocks**: Unauthorized financial advice, coverage guarantees, medical advice, competitor defamation
**Filters**: Israeli ID numbers, phone numbers, credit card numbers

---

## Security Checklist

- [ ] Sanitize user input before including in prompts
- [ ] Never log full prompts/responses (PII risk)
- [ ] Use `mask_pii_dict()` before sending customer data to Bedrock
- [ ] Validate output format before using
- [ ] Reject low-confidence AI responses
- [ ] Set appropriate IAM permissions (least privilege)
- [ ] Use guardrails for regulatory compliance

---

## References

- [Bedrock Converse API](https://docs.aws.amazon.com/bedrock/latest/userguide/conversation-inference-call.html)
- [Bedrock Prompt Caching](https://docs.aws.amazon.com/bedrock/latest/userguide/prompt-caching.html)
- [Bedrock Cross-Region Inference](https://docs.aws.amazon.com/bedrock/latest/userguide/cross-region-inference.html)
- [Claude Messages API on Bedrock](https://docs.aws.amazon.com/bedrock/latest/userguide/model-parameters-anthropic-claude-messages.html)
- [Anthropic Prompt Engineering](https://docs.anthropic.com/claude/docs/intro-to-prompting)
- [Token-Efficient Tool Use](https://docs.anthropic.com/en/docs/build-with-claude/tool-use/token-efficient-tool-use)
- [Bedrock Guardrails](https://docs.aws.amazon.com/bedrock/latest/userguide/guardrails.html)

---

*Last updated: 2026-02-08*
