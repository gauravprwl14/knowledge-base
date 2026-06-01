# 0041 — Wiki 3-Layer Context Threshold: 50 Articles Default, Configurable

- **Status**: Proposed
- **Date**: 2026-04-04
- **Deciders**: Architecture Team
- **Tags**: [wiki, context, documentation, llm-context]

## Context and Problem Statement

The wiki compiler auto-maintains a `wiki/CONTEXT.md` file that LLM agents and Claude Code sessions use to navigate the wiki without loading all articles. When the wiki is small (< 20 articles), a flat list in one file is sufficient. When the wiki grows large (200+ articles), a flat list exceeds practical LLM context limits. The question is: at what article count should the system switch from a flat `wiki/CONTEXT.md` to a two-level hierarchy (`wiki/CONTEXT.md` topic map + `wiki/{topic}/CONTEXT.md` per-topic article index), and should this threshold be configurable?

## Decision Drivers

- Flat list at 50 articles fits in approximately 2,000 tokens — within any model's working context window
- A topic map (L1) is useful even before the threshold as an orientation guide
- The threshold must be configurable: users with large wikis (500+ articles across many topics) may want a lower threshold; users with narrow wikis (30 articles, 2 topics) may never need L2
- The `ContextMaintainer` must not fork between two completely different code paths — the threshold gates L2 creation, not L1

## Considered Options

- **Option A**: Hardcoded threshold of 50 articles — L2 per-topic CONTEXT.md files created once total articles exceed 50
- **Option B**: Always create L2 (even for 1 article per topic) — consistent hierarchy but wasteful overhead for small wikis
- **Option C**: Never create L2 — flat list only, rely on search for navigation in large wikis
- **Option D**: Configurable threshold (default 50) via `.kms/config.json` + `WIKI_3LAYER_THRESHOLD` env var

## Decision Outcome

Chosen: **Option D — Configurable threshold with default 50**.

The 50-article default is chosen because: (a) a flat list of 50 articles × ~40 tokens per row = ~2,000 tokens, which fits comfortably in a Claude Code session context; (b) beyond 50 articles, per-topic grouping significantly reduces the cognitive load of navigating the wiki; (c) making it configurable via both `.kms/config.json` and an env var means it can be tuned per-deployment without a code change.

### Consequences

**Good:**
- Below threshold: single `wiki/CONTEXT.md` file — zero per-topic overhead
- Above threshold: automatic L1 + L2 hierarchy — large wikis remain navigable
- Configurable without code changes (`WIKI_3LAYER_THRESHOLD` env var)
- `ContextMaintainer` has a single code path that reads the threshold at runtime — no permanent branching

**Bad / Trade-offs:**
- At the exact threshold crossing (e.g. article 51 is added), a one-time migration creates all L2 CONTEXT.md files for existing topics — this is a slightly expensive one-time operation (one DB query + N file writes where N = number of topics)
- The default 50 is a heuristic, not a formally derived limit — some users may find it too high or too low

**Neutral:**
- L1 (`wiki/CONTEXT.md`) is always maintained regardless of threshold — it just changes format (flat list vs topic map)

## Pros and Cons of the Options

### Option A: Hardcoded 50

- ✅ Simple
- ❌ Cannot be tuned without a code change

### Option B: Always L2

- ✅ Consistent hierarchy
- ❌ Overhead for small wikis; many empty or near-empty per-topic CONTEXT.md files

### Option C: Flat list only

- ✅ Simplest implementation
- ❌ Unnavigable for large wikis

### Option D: Configurable (chosen)

- ✅ Works at any scale
- ✅ No code change to tune
- ❌ Slightly more complex `ContextMaintainer` (reads config at startup)
