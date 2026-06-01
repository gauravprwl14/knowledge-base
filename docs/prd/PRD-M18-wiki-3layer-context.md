# PRD: M18 — Wiki 3-Layer CONTEXT Hierarchy

## Status

`Draft`

**Created**: 2026-04-04
**Author**: Architecture
**Depends on**: M17 (Wiki Compiler)

---

## Business Context

When a wiki grows beyond approximately 50 articles, loading the full wiki directory in a Claude Code session exceeds practical context limits. A flat `wiki/CONTEXT.md` listing 200 articles is useless. The 3-layer CONTEXT hierarchy solves this by auto-maintaining an L1 topic map and per-topic L2 article indexes, so any session can orient to the full wiki by reading at most two files. The `ContextMaintainer` service inside `wiki-compiler` maintains these files automatically after every article write — no human ever edits them.

---

## User Stories

| As a... | I want to... | So that... |
|---------|-------------|-----------|
| LLM agent | Read `wiki/CONTEXT.md` | I see a topic map with article counts without loading all articles |
| Developer | Read `wiki/rag/CONTEXT.md` | I see an article index for the RAG topic specifically |
| Claude Code session | Navigate the wiki in ≤ 2 file reads | My context window is not blown by a flat article dump |
| Wiki compiler | Auto-update CONTEXT files after synthesis | Article indexes are always current without human intervention |

---

## Scope

**In scope:**
- `wiki/CONTEXT.md` (L1): topic-level map auto-maintained by `ContextMaintainer`
- `wiki/{topic}/CONTEXT.md` (L2): per-topic article index auto-maintained after each article write
- L3: full wiki articles (already in M17 scope)
- Threshold-gated L2 creation: L2 files only created when total articles > `wiki.3layerThreshold` (default 50)
- `ContextMaintainer` service in `services/wiki-compiler/app/services/context_maintainer.py`
- Env var `WIKI_3LAYER_THRESHOLD` to override default
- Pure Python string operations — no LLM call for CONTEXT generation

**Out of scope:**
- Manual CONTEXT.md editing (auto-overwritten on next compile)
- L0 (system-level) CONTEXT.md — that is the existing `docs/CONTEXT.md` for code docs
- Versioning or history of CONTEXT.md states

---

## Functional Requirements

| ID | Requirement | Priority |
|----|-------------|----------|
| FR-01 | `ContextMaintainer.rebuild_topic_context(topic)` regenerates `wiki/{topic}/CONTEXT.md` after every article write | Must |
| FR-02 | L2 CONTEXT.md format: Markdown table with columns `Article`, `Generated`, `Summary`, `Backlink Count` | Must |
| FR-03 | `ContextMaintainer.rebuild_root_context()` regenerates `wiki/CONTEXT.md` when total article count > `WIKI_3LAYER_THRESHOLD` | Must |
| FR-04 | L1 CONTEXT.md format: Markdown table with columns `Topic`, `Articles`, `Last Updated`, `Summary` | Must |
| FR-05 | Below threshold: `wiki/CONTEXT.md` is a flat article list (no topic sub-grouping) | Should |
| FR-06 | `WIKI_3LAYER_THRESHOLD` env var overrides the default 50 — also configurable via `.kms/config.json` `features.wiki["3layerThreshold"]` | Must |
| FR-07 | CONTEXT.md files are written atomically (write temp file → rename) to avoid partial reads | Should |
| FR-08 | If a topic directory is empty after article deletion, its L2 CONTEXT.md is removed | Could |

---

## Non-Functional Requirements

| Concern | Requirement |
|---------|-------------|
| Latency | CONTEXT rebuild < 500 ms (pure in-memory string ops, no LLM) |
| Correctness | CONTEXT.md always reflects the current state of `kms_wiki_articles` table |
| Size | L1 CONTEXT.md stays < 100 lines at all times (topic rows only, no article detail) |
| Atomicity | CONTEXT.md writes are atomic — no partially written files visible to readers |

---

## Data Model Changes

No new tables. `ContextMaintainer` reads `kms_wiki_articles` and `kms_backlinks` from PostgreSQL to compute article counts and backlink counts. No schema additions beyond M17.

---

## API Contract

No REST endpoints. CONTEXT maintenance is a side-effect of wiki compilation triggered by AMQP.

---

## Flow Diagram

```mermaid
sequenceDiagram
    autonumber
    participant WC as wiki-compiler (WikiCompileHandler)
    participant CM as ContextMaintainer
    participant DB as PostgreSQL (kms_wiki_articles, kms_backlinks)
    participant FS as File System (wiki/)

    WC->>CM: rebuild_topic_context(topic="rag")
    CM->>DB: SELECT slug, generated_at, summary FROM kms_wiki_articles WHERE topic='rag'
    CM->>DB: SELECT COUNT(*) FROM kms_backlinks WHERE target_file_id IN (article file_ids)
    DB-->>CM: article rows + backlink counts
    CM->>CM: render L2 Markdown table
    CM->>FS: write wiki/rag/CONTEXT.md (atomic temp+rename)

    WC->>CM: rebuild_root_context()
    CM->>DB: SELECT topic, COUNT(*), MAX(generated_at) FROM kms_wiki_articles GROUP BY topic
    DB-->>CM: topic summary rows
    alt total articles > WIKI_3LAYER_THRESHOLD
        CM->>CM: render L1 topic-map table
        CM->>FS: write wiki/CONTEXT.md
    else below threshold
        CM->>CM: render flat article list
        CM->>FS: write wiki/CONTEXT.md
    end
```

---

## Decisions Required

| # | Question | Options | Decision | ADR |
|---|---------|---------|----------|-----|
| 1 | At what article count does L2 split activate? | 20, 50, 100, configurable | 50, configurable | ADR-0041 |

---

## ADRs Written

- [x] [ADR-0041: Wiki 3-Layer Context Threshold](../architecture/decisions/0041-wiki-3layer-context-threshold.md)

---

## Sequence Diagrams Written

- [x] [26 — Wiki Compile Flow](../architecture/sequence-diagrams/26-wiki-compile-flow.md) (includes CONTEXT maintenance step)

---

## Feature Guide Written

- [x] [FOR-wiki-compiler.md](../development/FOR-wiki-compiler.md) (ContextMaintainer covered in §3 Code Structure and §4 Key Methods)

---

## Testing Plan

| Test Type | Scope | Coverage Target |
|-----------|-------|----------------|
| Unit | `ContextMaintainer.rebuild_topic_context()` — correct table rows | 80% |
| Unit | `rebuild_root_context()` below and above threshold | Must cover both branches |
| Unit | Atomic write: temp file renamed, original not partially visible | Must cover |
| Integration | Full wiki compile → L2 CONTEXT.md reflects new article | Key path |

---

## Rollout

| Item | Value |
|------|-------|
| Feature flag | Part of `features.wiki.enabled`; threshold configurable via `features.wiki["3layerThreshold"]` |
| Requires migration | No (uses existing `kms_wiki_articles` from M17) |
| Requires seed data | No |
| Dependencies | M17 (wiki compiler must be running) |
| Rollback plan | Disable `features.wiki.enabled`; CONTEXT.md files remain on disk but stop being updated |

---

## Linked Resources

- Architecture: [SMART-WIKI-ARCHITECTURE.md](../delivery-plan/SMART-WIKI-ARCHITECTURE.md) §2.3
- ADR: [ADR-0041: Wiki 3-Layer Context Threshold](../architecture/decisions/0041-wiki-3layer-context-threshold.md)
