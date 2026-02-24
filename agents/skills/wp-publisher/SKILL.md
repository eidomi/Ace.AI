---
name: wp-publisher
description: >-
  WordPress publishing operations including Elementor builder, Rank Math SEO,
  and Playwright browser verification. Use when working with post creation,
  HTML/Elementor publishing, SEO metadata, or visual verification.
---

# WordPress Publisher Skill

## Instructions

When users work with WordPress publishing, Elementor layouts, Rank Math SEO, or
Playwright verification:

1. Follow the action routing pattern in wp_publisher_handler.py
2. Ensure fresh PlaywrightVerifier per invocation (no singletons)
3. Use `_verifier_context()` context manager for browser cleanup
4. Apply Rank Math SEO metadata after post creation

## Action Routing

The WP Publisher Lambda dispatches actions via `event.get("action", "publish")`:

| Action | Description |
|--------|-------------|
| `publish` | Standard WP REST API publish |
| `elementor_publish` | S3 -> parse markdown -> media search -> Elementor layout -> create post -> Rank Math |
| `html_publish` | S3 -> parse markdown -> media search -> HTML template -> create post -> Rank Math |
| `verify` | Playwright visual verification of published post |
| `content_audit` | Audit single post content quality |
| `update_post` | Update existing post content/metadata |
| `unpublish` | Revert post to draft status |
| `bulk_audit` | Audit multiple posts |
| `optimize_rank_math` | Update Rank Math SEO fields |
| `search_images` | Search WordPress media library |

## Elementor Builder

### Architecture
- HTMLParser-based parsing (no regex -- ReDoS-safe)
- `_H2Splitter` splits HTML on `<h2>` boundaries
- `_FAQExtractor` extracts Q&A pairs for toggle widgets

### Layout Pattern
- Full-width image layout: image widget above, text widget below
  (every even-numbered content section)
- FAQ toggle widget with JSON-LD schema markup
- Author bio card with photo, social links

## Rank Math SEO (Migrated from Yoast)

Meta fields set via `wp_publisher.update_rank_math_meta()` after post creation:

```python
# Fields
rank_math_title        # SEO title
rank_math_description  # Meta description
rank_math_focus_keyword # Primary keyword
```

Applied in both standard publish and Elementor publish flows.

## Playwright Verification (Docker Lambda)

### Container Setup
- Base: `public.ecr.aws/lambda/python:3.12`
- `PLAYWRIGHT_BROWSERS_PATH=/opt/pw-browsers`
- Platform: `linux/amd64` (Apple Silicon compatibility)
- Chromium args: `--no-sandbox --disable-dev-shm-usage --single-process --disable-gpu`

### Critical Patterns

**Fresh verifier per invocation:**
```python
# WRONG: Singleton pattern (browser dies between warm starts)
_verifier = PlaywrightVerifier()

# RIGHT: Fresh instance each time
with _verifier_context() as verifier:
    result = verifier.verify(url)
```

**No f-string interpolation in page.evaluate():**
```python
# WRONG: JavaScript injection risk
page.evaluate(f"document.title === '{title}'")

# RIGHT: Pass as Playwright arg parameter
page.evaluate("(title) => document.title === title", title)
```

## Image Sourcing (3-Tier Strategy)

1. **Tier 1**: WordPress media library keyword search
2. **Tier 2**: WordPress recent media (no keyword filter)
3. **Tier 3**: Unsplash stock images (fallback)

## Publisher Agent (Orchestrator)

The Publisher Agent Lambda (`seo-publisher-agent`) orchestrates publishing:

| Mode | Flow |
|------|------|
| `enhance` | Score articles -> queue weak ones for improvement |
| `publish` | Score -> RAG -> Elementor -> audit -> verify |
| `audit` | Audit live posts -> fix or unpublish |

- Max 30 Bedrock Converse turns per invocation
- Model: `global.anthropic.claude-sonnet-4-5-20250929-v1:0`

## Debugging

### Elementor Layout Broken
- Check `_H2Splitter` output for malformed HTML boundaries
- Verify media search returned valid image URLs
- Check FAQ extraction for empty Q&A pairs

### Playwright Verification Timeout
- Increase `wait_for` timeout for JS-heavy pages
- Check Chromium args are present (especially `--no-sandbox`)
- Verify Docker image was built with `linux/amd64` platform

### Rank Math Not Applied
- Verify `update_rank_math_meta()` runs AFTER `create_post()`
- Check WP REST API credentials have `edit_posts` capability
- Confirm Rank Math plugin is active on target site
