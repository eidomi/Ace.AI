---
name: cdk-deployment
description: >-
  CDK deployment validation and troubleshooting for the SEO Agent stack.
  Use when synthesizing, deploying, or debugging CDK infrastructure including
  Lambda functions, DynamoDB tables, API Gateway, and Step Functions.
---

# CDK Deployment Skill

## Instructions

When users need to validate, deploy, or troubleshoot CDK infrastructure:

1. Always run `cdk synth` before `cdk deploy` to catch errors early
2. Verify env var consistency between CDK stack and Lambda handlers
3. Check IAM permissions follow least privilege
4. Validate DynamoDB table schemas match application code expectations

## Commands

### Validate Stack (Safe - No Changes)
```bash
cd seo-agent/cdk
source ../.venv/bin/activate
PYTHONPATH=../src:. npx cdk synth
```

### Deploy to AWS (Destructive - Requires Confirmation)
```bash
cd seo-agent/cdk
source ../.venv/bin/activate
PYTHONPATH=../src:. npx cdk deploy
```

### Diff Changes Before Deploy
```bash
cd seo-agent/cdk
PYTHONPATH=../src:. npx cdk diff
```

## Stack Architecture

**Stack file**: `seo-agent/cdk/seo_agent_stack.py`

### Lambda Functions (8 Total)

| # | Function | Runtime | Memory | Timeout |
|---|----------|---------|--------|---------|
| 1 | `seo-wordpress-collector` | Python 3.11 zip | 512 MB | 60s |
| 2 | `seo-analyzer` | Python 3.11 zip | 1024 MB | 30s |
| 3 | `seo-report-generator` | Python 3.11 zip | 1024 MB | 120s |
| 4 | `seo-content-agent` | Python 3.11 zip | 2048 MB | 10 min |
| 5 | `seo-dashboard-api` | Python 3.11 zip | 512 MB | 30s |
| 6 | `seo-publisher-agent` | Python 3.11 zip | 2048 MB | 10 min |
| 7 | `seo-wp-publisher` | Python 3.12 Docker | 2048 MB | 10 min |
| 8 | `seo-ws-handler` | Python 3.11 zip | 256 MB | 10s |

### DynamoDB Tables

- `seo-agent-jobs` — Job tracking (PK: job_id)
- `seo-agent-sites` — Site registry (PK: site_id, GSI: user-index)
- `seo-ws-connections` — WebSocket connections (PK: connection_id, SK: job_id, GSI: job-index)
- `seo-api-keys` — API key auth (PK: key_hash)

## Validation Checklist

Before deploying, verify:

1. **Env var consistency** — Every `os.environ["X"]` in handlers has a matching
   `environment={"X": ...}` in the CDK Lambda definition
2. **IAM least privilege** — New permissions are scoped to specific resources,
   not `Resource: "*"`
3. **DynamoDB schema match** — Table key schemas and GSIs match application
   code's `query()` and `put_item()` calls
4. **No secrets in env vars** — Credentials go through Secrets Manager or
   DynamoDB encrypted tables, never plain env vars
5. **Docker platform** — WP Publisher uses `platform=linux/amd64` for Apple
   Silicon compatibility

## Common Issues

### CDK Synth Fails with Import Error
```
PYTHONPATH must include both ../src and current directory:
PYTHONPATH=../src:. npx cdk synth
```

### Lambda Layer Size Exceeds Limit
Check that `requirements.txt` doesn't include dev dependencies. Use
`pip install -t .layer/python -r requirements.txt` with production deps only.

### Docker Build Fails on Apple Silicon
Ensure `platform=Platform.LINUX_AMD64` is set on the Docker Lambda.
