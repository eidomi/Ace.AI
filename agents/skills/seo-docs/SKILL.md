---
name: seo-docs
description: >-
  Search and reference SEO Agent platform documentation including architecture,
  API schemas, Bedrock patterns, and development guides. Use when looking for
  docs about pipelines, Lambda functions, DynamoDB schemas, or agent patterns.
---

# SEO Agent Documentation Reference

## Instructions

When users ask questions about the SEO Agent platform architecture, API schemas,
deployment patterns, or development workflows:

1. Automatically activate for queries about platform components, architecture,
   or configuration
2. Search project documentation files including CLAUDE.md, BEDROCK-PATTERNS.md,
   FIRECRAWL-BEST-PRACTICES.md, and Lambda architecture docs
3. Return results with specific file paths and line references
4. Include relevant code examples from the codebase
5. Suggest related documentation when helpful

## Documentation Index

| Document | Path | Content |
|----------|------|---------|
| Project Overview | `.claude/CLAUDE.md` | Architecture, commands, patterns, all Lambda specs |
| Bedrock Patterns | `.claude/BEDROCK-PATTERNS.md` | Model IDs, inference profiles, Converse vs InvokeModel |
| Firecrawl Guide | `FIRECRAWL-BEST-PRACTICES.md` | All endpoints, Browser Sandbox, LangChain integration |
| LangChain Analysis | `LANGCHAIN-INTEGRATION-ANALYSIS.md` | Post-migration architecture, agent comparison |
| Lambda Warmup | `LAMBDA_WARMUP_GUIDE.md` | EventBridge rules for cold start elimination |
| Lambda Architecture | `seo-agent/docs/LAMBDA-ARCHITECTURE.md` | Per-Lambda specs, I/O, triggers, actions |
| SEO Agent Runbook | `seo-agent/docs/SEO-AGENT-RUNBOOK.md` | Operational runbook |
| Detailed Agent Docs | `seo-agent/CLAUDE.md` | API schemas, tool descriptions, scoring rules |

## Architecture Quick Reference

### Three Pipelines

1. **Audit Pipeline** — WordPress site analysis via Step Functions
   - Flow: collect -> analyze -> report -> notify
   - Lambdas: `seo-wordpress-collector` -> `seo-analyzer` -> `seo-report-generator`

2. **Content Pipeline** — Autonomous article generation
   - Bedrock Converse API + Firecrawl + LangGraph agent loop
   - Lambda: `seo-content-agent` (2048 MB, 10 min timeout)

3. **Publishing Pipeline** — Score -> enhance -> Elementor publish -> Playwright verify
   - Lambdas: `seo-publisher-agent` + `seo-wp-publisher` (Docker with Chromium)

### Key Components

- **API Gateway**: `https://api.aiagentssee.com/v1/`
- **Auth**: Dual (Cognito JWT + API Key via Lambda authorizer)
- **Region**: eu-north-1
- **WebSocket**: Real-time progress via DynamoDB + API Gateway v2
- **Frontend**: Static HTML/JS + Tailwind CSS at `seo-agent/frontend/`

## Examples

**User asks: "How does the content pipeline work?"**
-> Reference Content Agent handler flow, Bedrock model config, tool descriptions

**User asks: "What model ID should I use?"**
-> Reference BEDROCK-PATTERNS.md for model IDs and inference profiles

**User asks: "How is authentication handled?"**
-> Reference dual auth pattern in CLAUDE.md: JWT + API Key

**User asks: "What DynamoDB tables exist?"**
-> Reference CDK stack for table definitions, key schemas, GSIs
