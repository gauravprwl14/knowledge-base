# 0042 — Obsidian Backlink Format: Double-Bracket Wikilinks

- **Status**: Proposed
- **Date**: 2026-04-04
- **Deciders**: Architecture Team
- **Tags**: [wiki, obsidian, backlinks, markdown]

## Context and Problem Statement

Wiki articles cross-reference each other. We need to choose a link format for these cross-references. The two standard options are Markdown hyperlinks (`[text](path)`) and Obsidian wikilinks (`[[slug]]`). The format matters because: (1) the `BacklinkExtractor` in wiki-compiler parses cross-references from article bodies to register rows in `kms_backlinks`; (2) wiki articles are stored in the user's Obsidian vault and should render natively in Obsidian's graph view.

## Decision Drivers

- Wiki articles live in the user's Obsidian vault — native Obsidian rendering is a core UX requirement
- Obsidian graph view only follows `[[wikilinks]]`, not Markdown `[text](path)` links, for its relationship graph
- `BacklinkExtractor` needs a simple, unambiguous regex pattern to extract cross-references
- The format must not break when the article is rendered outside Obsidian (e.g. in a Markdown viewer or KMS web UI)

## Considered Options

- **Option A**: Obsidian `[[wikilinks]]` (double-bracket, slug only) — renders in Obsidian graph view; parseable by simple regex `\[\[([^\]]+)\]\]`
- **Option B**: Markdown relative hyperlinks `[text](../topic/slug.md)` — standard Markdown, renders anywhere but Obsidian graph view does not follow them
- **Option C**: Both — LLM generates both formats in each article (`[[slug]]` for Obsidian + `[text](../topic/slug.md)` as the link text)

## Decision Outcome

Chosen: **Option A — Obsidian `[[wikilinks]]`**.

The primary rendering environment for wiki articles is the user's Obsidian vault. Obsidian's graph view only follows wikilinks — Markdown relative links are invisible to the graph. The `BacklinkExtractor` regex `\[\[([^\]]+)\]\]` is trivial and unambiguous. While wikilinks do not render as hyperlinks in plain Markdown viewers, this is acceptable because: (1) wiki articles are generated content intended for Obsidian + KMS search, not for publication; (2) KMS web UI can post-process wikilinks to render them as links.

### Consequences

**Good:**
- Obsidian graph view displays the full wiki relationship network natively — no plugin or configuration needed
- `BacklinkExtractor` regex is simple and reliable (`\[\[([^\]]+)\]\]`)
- `BacklinkRegistrar.register()` calls are idempotent via `ON CONFLICT DO NOTHING` — duplicate wikilinks in an article body do not create duplicate backlinks
- LLM article synthesis prompt is simpler: "use `[[slug]]` for cross-references" rather than two competing formats

**Bad / Trade-offs:**
- Wikilinks do not render as clickable links in GitHub Markdown preview or standard Markdown renderers
- `[[slug]]` does not include display text — articles must use slugs as natural-language-readable identifiers (enforced by `WikiFileWriter` slug generation: kebab-case from article title)
- If wiki articles are ever exported outside the Obsidian vault (e.g. to a GitHub wiki), wikilinks must be converted to Markdown links — a post-processing step

**Neutral:**
- Option C (both formats) was rejected because it clutters article bodies and makes the LLM synthesis prompt more complex without a significant benefit

## Pros and Cons of the Options

### Option A: Obsidian `[[wikilinks]]` (chosen)

- ✅ Obsidian graph view follows them natively
- ✅ Simple extractor regex
- ❌ Not standard Markdown — does not render as links outside Obsidian

### Option B: Markdown relative links

- ✅ Standard Markdown — renders as links everywhere
- ❌ Obsidian graph view does not follow them
- ❌ Relative paths are fragile if articles are reorganised between topic directories

### Option C: Both formats

- ✅ Works in all environments
- ❌ Doubles the link syntax in article bodies
- ❌ Increases LLM prompt complexity
- ❌ No clear benefit over Option A for the primary rendering environment (Obsidian)
