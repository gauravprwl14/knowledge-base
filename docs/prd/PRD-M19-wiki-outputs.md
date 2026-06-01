# PRD: M19 — Wiki Output Filing Pipeline

## Status

`Draft`

**Created**: 2026-04-04
**Author**: Architecture
**Depends on**: M17 (Wiki Compiler), M04 (Embedding Pipeline)

---

## Business Context

LLM workflows and Claude Code sessions regularly produce secondary outputs: Marp slide decks, matplotlib PNG images, and synthesised Markdown reports. Today these outputs are either discarded or stored ad hoc. Without a format-aware filing pipeline, outputs are not discoverable in search, not linked back to the source articles that inspired them, and not visible in Obsidian. The wiki output pipeline files every LLM-generated artefact into `wiki/outputs/`, writes structured YAML frontmatter, registers backlinks to source articles, and triggers re-embedding so outputs become searchable alongside raw content.

---

## User Stories

| As a... | I want to... | So that... |
|---------|-------------|-----------|
| LLM agent | File a generated Marp deck into `wiki/outputs/` | It's discoverable in Obsidian and in KMS search |
| Developer | Know which source articles produced a given output | I can trace provenance using backlinks |
| Knowledge worker | Search for "visualisation of RAG pipeline" | The filed PNG description returns in results |
| LLM agent | Trigger re-embedding after filing an output | The output is immediately searchable |

---

## Scope

**In scope:**
- `wiki/outputs/` directory structure inside the user's configured wiki output path
- Output types: Markdown reports, Marp slides (`.md` with `marp: true`), PNG/SVG visualisations
- YAML frontmatter requirements for all filed outputs
- `kms_files` row creation with `wiki_source = true` and `output_type` tag
- `kms_backlinks` registration linking output → source articles (`link_type = 'wiki_synthesis'`)
- `FileDiscoveredMessage` published to `kms.embed` after filing
- `/wiki-output-file` Claude Code skill (simple wrapper that calls the pipeline)

**Out of scope:**
- Rendering outputs in the KMS web UI (M11)
- Executing Marp to produce HTML/PDF — filing only
- Storing binary blobs in the DB (files live on disk; DB holds metadata only)

---

## Functional Requirements

| ID | Requirement | Priority |
|----|-------------|----------|
| FR-01 | `OutputFiler.file(content, output_type, source_article_slugs, title)` writes file to `wiki/outputs/{output_type}/{slug}.{ext}` | Must |
| FR-02 | YAML frontmatter written for all Markdown outputs: `wiki_type: output`, `output_type`, `source_slugs`, `generated_at`, `title` | Must |
| FR-03 | PNG/SVG outputs stored with a companion `{filename}.meta.json` containing provenance (source slugs, generated_at, model) | Should |
| FR-04 | INSERT into `kms_files` with `wiki_source = true` and `mime_type` | Must |
| FR-05 | INSERT into `kms_backlinks` for each `source_article_slug` → output file (`link_type = 'wiki_synthesis'`) | Must |
| FR-06 | Publish `FileDiscoveredMessage` to `kms.embed` so output is indexed | Must |
| FR-07 | Slug derived from `title` — kebab-cased, with `{YYYY-MM-DD}-` prefix to prevent collisions | Must |
| FR-08 | If output file already exists at path, overwrite and update `kms_files` row (idempotent) | Must |

---

## Non-Functional Requirements

| Concern | Requirement |
|---------|-------------|
| Latency | File + DB insert + queue publish < 2 s |
| Idempotency | Re-filing same slug overwrites file; `kms_files` row UPSERTed; `kms_backlinks` `ON CONFLICT DO NOTHING` |
| Isolation | `OutputFiler` never touches files outside `wiki/outputs/` |

---

## Data Model Changes

```sql
-- No new tables. Reuses kms_files (wiki_source=true), kms_backlinks, kms_wiki_articles.
-- Suggested kms_files tag for output type:
-- INSERT kms_files ... with metadata_json->'output_type' = 'marp_slide' | 'markdown_report' | 'image'
```

---

## API Contract

No new REST endpoints. Filing triggered programmatically or via `/wiki-output-file` Claude Code skill.

---

## Flow Diagram

```mermaid
sequenceDiagram
    autonumber
    participant CC as Claude Code (/wiki-output-file)
    participant OF as OutputFiler (services/wiki-compiler)
    participant FS as File System (wiki/outputs/)
    participant DB as PostgreSQL (kms_files, kms_backlinks)
    participant MQ as RabbitMQ (kms.embed)

    CC->>OF: file(content, output_type, source_slugs, title)
    OF->>OF: derive slug, determine extension
    OF->>OF: build YAML frontmatter
    OF->>FS: write wiki/outputs/{output_type}/{slug}.md
    OF->>DB: INSERT kms_files (wiki_source=true, mime_type)
    loop For each source_slug
        OF->>DB: INSERT kms_backlinks ON CONFLICT DO NOTHING
    end
    OF->>MQ: publish FileDiscoveredMessage { file_id, path, mime_type }
```

---

## Decisions Required

| # | Question | Options | Decision | ADR |
|---|---------|---------|----------|-----|
| 1 | Where to store image provenance? | Sidecar .meta.json, DB JSONB column, both | Sidecar .meta.json | Pending |

---

## ADRs Written

- [ ] No dedicated ADR — output filing follows wiki compiler patterns (ADR-0037)

---

## Sequence Diagrams Written

- [x] [26 — Wiki Compile Flow](../architecture/sequence-diagrams/26-wiki-compile-flow.md) (OutputFiler is a sub-component of wiki-compiler)

---

## Feature Guide Written

- [x] [FOR-wiki-compiler.md](../development/FOR-wiki-compiler.md) (OutputFiler covered in §3 Code Structure)

---

## Testing Plan

| Test Type | Scope | Coverage Target |
|-----------|-------|----------------|
| Unit | `OutputFiler.file()` — Markdown + PNG paths | 80% |
| Unit | Frontmatter generation for each output_type | Must cover |
| Unit | Idempotent re-file: file overwritten, UPSERT kms_files | Must cover |
| Integration | File → kms_files INSERT → kms.embed publish | Key path |

---

## Rollout

| Item | Value |
|------|-------|
| Feature flag | `features.wiki.enabled` (same as M17) |
| Requires migration | No (uses existing schema from M17) |
| Requires seed data | No |
| Dependencies | M17 (wiki compiler service must be deployed) |
| Rollback plan | Disable `features.wiki.enabled`; filed outputs remain on disk and in search |

---

## Linked Resources

- Architecture: [SMART-WIKI-ARCHITECTURE.md](../delivery-plan/SMART-WIKI-ARCHITECTURE.md) §2 (output filing is part of wiki compiler scope)
