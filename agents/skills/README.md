# Agent Skills

This directory contains specialized Agent Skills for Ace Browser backend development.

Unlike general context files, skills are shared, "on-demand" expertise that
multiple AI agents (such as Claude Code, Gemini CLI, GitHub Copilot, etc.) can
activate when relevant to your request.

## How to Use

To use a skill, you must first install it into your workspace. Creating a
symlink is preferred so that the skill stays up-to-date:

```bash
mkdir -p .claude/skills
ln -s "$(pwd)/agents/skills/<skill-name>" .claude/skills/
```

Once installed, your agent (e.g. Claude Code when using `.claude/skills`)
will automatically detect when a skill is relevant to your request and ask for
permission to activate it.

## Available Skills

| Skill | Description |
|-------|-------------|
| [ace-docs](ace-docs/) | Architecture reference: system topology, service inventory, data flow, design rationale |
| [ai-gateway](ai-gateway/) | AI service layer: SSE streaming, anonymization, model routing, caching, circuit breakers |
| [sync-service](sync-service/) | User data & sync: MySQL schema, sync protocol, conflict resolution, zero-knowledge encryption |
| [event-pipeline](event-pipeline/) | Event pipeline: Protobuf, telemetry ingestion, Flink, BigQuery, deduplication, AdTech data flow |
| [gke-deployment](gke-deployment/) | Infrastructure: GKE Autopilot, HPA, K8s manifests, Redis cluster, Docker, observability, cost |
| [test-runner](test-runner/) | Test execution: Go testing patterns, Python pytest, mocking strategies, load testing |

## Architecture Context

These skills are based on the [Ace Browser Backend Architecture](../../ace-ai-backend-architecture.md)
design document, which covers:

- **6 microservices**: ai-gateway (Python/FastAPI), user-service, sync-service, telemetry-ingestion (Go), stream-processor (Java/Flink), internal-api (Go)
- **Scale target**: 1M DAU, 5M AI requests/day, 20B telemetry events/day
- **Key technologies**: GCP (GKE, Cloud SQL, Memorystore, BigQuery, Pub/Sub), Anthropic/OpenAI/Google AI, Apache Flink, Aerospike

## Contributing

New skills should be self-contained within their own directory under
`agents/skills/`. Each skill requires a `SKILL.md` file at its root with a name
and description in the YAML frontmatter.
