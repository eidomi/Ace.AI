---
name: test-runner
description: >-
  Test execution for the SEO Agent platform with proper PYTHONPATH, moto
  patterns, and coverage reporting. Use when running unit tests, integration
  tests, or debugging test failures.
---

# Test Runner Skill

## Instructions

When users need to run tests, debug test failures, or check coverage:

1. Always use `PYTHONPATH=src` prefix for all pytest commands
2. Activate virtualenv: `source .venv/bin/activate`
3. Never modify existing tests (project rule -- tests validate production behavior)
4. Use `-x` flag to stop on first failure for faster feedback

## Commands

### Unit Tests (951 tests, 88% coverage)
```bash
cd seo-agent
source .venv/bin/activate
PYTHONPATH=src pytest tests/unit/ -v
```

### Single Test File
```bash
PYTHONPATH=src pytest tests/unit/test_meta_analyzer.py -v
```

### Single Test
```bash
PYTHONPATH=src pytest tests/unit/test_meta_analyzer.py::test_optimal_title -v
```

### With Coverage
```bash
PYTHONPATH=src pytest tests/unit/ --cov=seo_agent --cov-report=html
```

### Integration Tests (moto-based, no credentials needed)
```bash
PYTHONPATH=src pytest tests/integration/test_dashboard_integration.py \
  tests/integration/test_wp_publisher_integration.py \
  tests/integration/test_content_agent_integration.py \
  tests/integration/test_storage_integration.py \
  tests/integration/test_seo_validator_on_real_articles.py -v
```

### Live WordPress Integration Tests
```bash
WP_TEST_URL=https://ec-exhibits.com WP_TEST_USER=Yehuda \
  WP_TEST_APP_PASSWORD="..." \
  PYTHONPATH=src pytest tests/integration/test_wordpress_publisher_live.py -v -m integration
```

### Frontend E2E Tests
```bash
cd seo-agent/frontend && npx playwright test
```

### Quick Failure Check
```bash
cd seo-agent && PYTHONPATH=src pytest tests/unit/ -v --tb=short -x
```

## moto Testing Patterns

### Use @mock_aws Decorator (Not Context Manager)
```python
from moto import mock_aws

@mock_aws
def test_dynamodb_operations():
    # Create table inside mock context
    dynamodb = boto3.resource("dynamodb", region_name="eu-north-1")
    table = dynamodb.create_table(...)
    # ... test code
```

### Reload Modules That Create Resources at Import Time
```python
@mock_aws
def test_handler():
    # Module creates boto3 resources at import time
    # Must reload INSIDE mock context
    import importlib
    import seo_agent.handlers.my_handler as handler_module
    importlib.reload(handler_module)
    # Now handler_module uses mocked AWS
```

### Mock Class AFTER Reload
```python
@mock_aws
def test_with_class_mock():
    importlib.reload(handler_module)
    with patch.object(handler_module, "ClassName") as mock_class:
        # ... test code
```

### DynamoDB Schema Must Match CDK Stack
Test table schemas must match `seo_agent_stack.py` definitions.
Check: key schema, GSIs, attribute types.

## Anti-Patterns to Avoid

| Anti-Pattern | Why It's Wrong | Fix |
|-------------|----------------|-----|
| `put_item` for status transitions | Overwrites existing fields | Use `update_item` |
| Patching service classes instead of HTTP | Tests mock behavior, not production logic | Use `@mock_aws` |
| Module not reloaded in mock context | Tests hit real AWS | `importlib.reload()` inside `@mock_aws` |
| Asserting mock calls, not DB state | Circular validation | Query DynamoDB to verify end state |
| Test runtime <1ms | Shallow mocks | Ensure tests exercise real logic |

## TDD Workflow

Follow red-green-refactor:

1. **Red**: Write failing test first
2. **Green**: Write minimum code to pass
3. **Refactor**: Clean up while tests stay green

```bash
# Run in watch mode during development
PYTHONPATH=src pytest tests/unit/test_my_feature.py -v --tb=short -x
```
