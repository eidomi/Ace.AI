# Agent Skills

This directory contains specialized Agent Skills for SEO Agent platform development.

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
| [seo-docs](seo-docs/) | Search and reference project documentation, architecture, and API schemas |
| [cdk-deployment](cdk-deployment/) | CDK synth/deploy validation, stack patterns, and troubleshooting |
| [content-pipeline](content-pipeline/) | Content agent workflow: article creation, enhancement, optimization |
| [wp-publisher](wp-publisher/) | WordPress publishing: Elementor, Rank Math, Playwright verification |
| [firecrawl](firecrawl/) | Firecrawl API integration: scraping, browser sandbox, retry patterns |
| [test-runner](test-runner/) | Test execution with proper PYTHONPATH, moto patterns, coverage |

## Contributing

New skills should be self-contained within their own directory under
`agents/skills/`. Each skill requires a `SKILL.md` file at its root with a name
and description in the YAML frontmatter.
