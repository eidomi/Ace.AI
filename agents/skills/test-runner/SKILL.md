---
name: test-runner
description: >-
  Test execution patterns for Ace Browser backend services including Go testing
  for user-service/sync-service/telemetry, Python pytest for ai-gateway,
  Flink integration tests, and load testing strategies.
---

# Test Runner Skill

## Instructions

When users need to run tests, debug test failures, or check coverage:

1. Use the appropriate test framework per language (Go `testing`, Python `pytest`)
2. Follow TDD red-green-refactor cycle
3. Mock external dependencies (LLM APIs, Redis, MySQL, Pub/Sub)
4. Never modify existing tests unless explicitly instructed

## Go Services (user-service, sync-service, telemetry-ingestion)

### Unit Tests
```bash
cd <service-dir>
go test ./... -v -race -count=1
```

### Single Package
```bash
go test ./handler/ -v -run TestHandleCommit
```

### With Coverage
```bash
go test ./... -coverprofile=coverage.out -covermode=atomic
go tool cover -html=coverage.out -o coverage.html
```

### Integration Tests (with testcontainers)
```bash
go test ./... -tags=integration -v -timeout=120s
```

### Go Testing Patterns

**Table-driven tests:**
```go
func TestConflictResolution(t *testing.T) {
    tests := []struct {
        name       string
        entityType string
        want       ConflictStrategy
    }{
        {"bookmark merge", "bookmark", StrategyMerge},
        {"password prompt", "password", StrategyPromptUser},
        {"history append", "history", StrategyAppendOnly},
        {"tab lww", "tab", StrategyLastWriteWins},
    }
    for _, tt := range tests {
        t.Run(tt.name, func(t *testing.T) {
            got := entityStrategy[tt.entityType]
            if got != tt.want {
                t.Errorf("got %v, want %v", got, tt.want)
            }
        })
    }
}
```

**Redis mocking (miniredis):**
```go
import "github.com/alicebob/miniredis/v2"

func TestDedup(t *testing.T) {
    mr := miniredis.RunT(t)
    rdb := redis.NewClient(&redis.Options{Addr: mr.Addr()})
    checker := dedup.NewChecker(rdb)
    // ... test dedup logic
}
```

**MySQL mocking (sqlmock):**
```go
import "github.com/DATA-DOG/go-sqlmock"

func TestSyncCommit(t *testing.T) {
    db, mock, err := sqlmock.New()
    require.NoError(t, err)
    defer db.Close()

    mock.ExpectBegin()
    mock.ExpectQuery("SELECT COALESCE").WillReturnRows(
        sqlmock.NewRows([]string{"version"}).AddRow(42),
    )
    // ... test commit handler
}
```

## Python Service (ai-gateway)

### Unit Tests
```bash
cd ai-gateway
source .venv/bin/activate
pytest tests/unit/ -v
```

### Single Test
```bash
pytest tests/unit/test_anonymizer.py::test_email_detection -v
```

### With Coverage
```bash
pytest tests/unit/ --cov=src --cov-report=html
```

### Quick Failure Check
```bash
pytest tests/unit/ -v --tb=short -x
```

### Python Testing Patterns

**Async test functions:**
```python
import pytest
from httpx import AsyncClient

@pytest.mark.asyncio
async def test_chat_endpoint():
    async with AsyncClient(app=app, base_url="http://test") as client:
        response = await client.post("/v1/chat/completions", json={...})
        assert response.status_code == 200
```

**Redis mocking (fakeredis):**
```python
import fakeredis.aioredis

@pytest.fixture
def redis_client():
    return fakeredis.aioredis.FakeRedis()

async def test_token_budget(redis_client):
    tracker = TokenBudgetTracker(redis_client)
    allowed = await tracker.check_and_consume("user_1", UserTier.FREE)
    assert allowed is True
```

**LLM provider mocking:**
```python
from unittest.mock import AsyncMock, patch

@patch("ai_gateway.providers.anthropic.stream")
async def test_streaming(mock_stream):
    async def fake_stream(*args, **kwargs):
        yield StreamChunk(type="content_delta", text="Hello")
    mock_stream.return_value = fake_stream()
    # ... test streaming logic
```

## Load Testing

```bash
# k6 for HTTP load testing
k6 run --vus 100 --duration 60s tests/load/ai_chat.js

# vegeta for raw throughput testing
echo "POST https://api.acebrowser.com/v1/events/batch" | \
    vegeta attack -rate=1000/s -duration=30s | vegeta report
```

## Anti-Patterns to Avoid

| Anti-Pattern | Why It's Wrong | Fix |
|-------------|----------------|-----|
| Testing with real LLM APIs | Slow, expensive, flaky | Mock provider clients |
| Shared test state | Tests depend on execution order | Use `t.Parallel()` / fresh fixtures |
| Testing internal implementation | Brittle, breaks on refactor | Test public API behavior |
| Skipping race detector | Misses concurrency bugs | Always use `-race` in Go |
| Mocking Redis instead of using miniredis | Tests don't validate Redis commands | Use miniredis for realistic testing |
