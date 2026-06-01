# PRD: M20 — Wiki Health Check

## Status

`Draft`

**Created**: 2026-04-04
**Author**: Architecture
**Depends on**: M17 (Wiki Compiler), M18 (3-Layer Context)

---

## Business Context

A wiki that is never audited degrades over time: articles become stale when source files are updated, orphan articles accumulate after source files are deleted, entire topics collect files without ever being compiled, and articles on overlapping topics can contradict each other. The `/wiki-health-check` Claude Code skill provides a periodic audit that detects these issues and files a human-readable health report back into `wiki/health-reports/` — making the audit visible in Obsidian and searchable in KMS alongside all other content.

---

## User Stories

| As a... | I want to... | So that... |
|---------|-------------|-----------|
| Knowledge worker | Run `/wiki-health-check` | I get a list of stale, orphaned, and gap topics to act on |
| Developer | See a health report in `wiki/health-reports/` | Audit history is preserved in Obsidian |
| LLM agent | Query health report in KMS search | I can include health status in synthesis prompts |
| Admin | Know which topics need re-compilation | I can schedule `/wiki-compile {topic}` for each gap |

---

## Scope

**In scope:**
- `/wiki-health-check` Claude Code skill publishing `WikiHealthMessage` to `kms.wiki.health` queue
- `HealthCheckHandler` in `wiki-compiler` consuming `kms.wiki.health`
- Five analysis types: orphan detection, stale detection, gap detection, consistency check (LLM-gated), connection suggestions
- Health report Markdown file filed into `wiki/health-reports/health-report-{YYYY-MM-DD}.md`
- Report filed as `kms_wiki_articles` row with `wiki_type = 'health_report'`
- Report published to `kms.embed` so it is searchable

**Out of scope:**
- Automatic remediation (re-compile stale articles) — requires explicit user confirmation via `/wiki-compile`
- Auto-fill gaps without explicit flag (`wiki.health.autoFillGaps = false` by default)
- Web UI for health dashboard (M11)

---

## Functional Requirements

| ID | Requirement | Priority |
|----|-------------|----------|
| FR-01 | `/wiki-health-check` skill publishes `WikiHealthMessage { user_id, include_consistency_check? }` to `kms.wiki.health` | Must |
| FR-02 | Orphan detection: articles with zero `kms_backlinks` targeting them AND source files no longer in `kms_files` | Must |
| FR-03 | Stale detection: `MAX(kms_files.updated_at)` for source_file_ids > `kms_wiki_articles.generated_at` | Must |
| FR-04 | Gap detection: topics with ≥ `wiki.autoTriggerThreshold` files in `kms_files` but zero `kms_wiki_articles` rows | Must |
| FR-05 | Consistency check: LLM prompt comparing article summary pairs — only when `llm.enabled = true` | Should |
| FR-06 | Connection suggestions: topic pairs with Jaccard similarity > 0.3 on `source_file_ids` but no cross-article backlinks | Could |
| FR-07 | Health report written to `wiki/health-reports/health-report-{YYYY-MM-DD}.md` with standard YAML frontmatter | Must |
| FR-08 | Report filed as `kms_wiki_articles` row (`wiki_type = 'health_report'`) and published to `kms.embed` | Must |
| FR-09 | If `wiki.health.autoFillGaps = true`, publish `WikiCompileMessage` for each gap topic | Could |
| FR-10 | Health check emits OTel spans and structured logs for each analysis phase | Must |

---

## Non-Functional Requirements

| Concern | Requirement |
|---------|-------------|
| Performance | Orphan/stale/gap checks complete in < 5 s for up to 500 articles (pure SQL) |
| LLM dependency | Consistency check skipped gracefully when `llm.enabled = false` — report still filed |
| Idempotency | Re-running health check on the same day overwrites the report file for that date |

---

## Data Model Changes

No new tables. Health check reads:
- `kms_wiki_articles` (all rows for `user_id`)
- `kms_backlinks` (target counts per article)
- `kms_files` (source file existence and `updated_at`)

Health report filed using existing `kms_wiki_articles` UPSERT pattern from M17.

---

## API Contract

No new REST endpoints. Health check triggered via Claude Code skill → AMQP.

---

## Flow Diagram

```mermaid
sequenceDiagram
    autonumber
    participant CC as Claude Code (/wiki-health-check)
    participant MQ as RabbitMQ (kms.wiki.health)
    participant HC as HealthCheckHandler (wiki-compiler)
    participant DB as PostgreSQL
    participant LLM as LLM (optional)
    participant FS as File System (wiki/health-reports/)
    participant EQ as RabbitMQ (kms.embed)

    CC->>MQ: publish WikiHealthMessage { user_id }
    MQ-->>HC: consume WikiHealthMessage
    HC->>DB: orphan query (backlink count = 0)
    HC->>DB: stale query (source updated_at > generated_at)
    HC->>DB: gap query (topics with files but no articles)
    HC->>HC: connection suggestions (Jaccard on source_file_ids)
    opt llm.enabled = true
        HC->>LLM: consistency check prompts
        LLM-->>HC: contradiction flags
    end
    HC->>HC: render health report Markdown
    HC->>FS: write wiki/health-reports/health-report-{date}.md
    HC->>DB: UPSERT kms_wiki_articles (wiki_type='health_report')
    HC->>EQ: publish FileDiscoveredMessage
    HC->>MQ: ack()
```

---

## Decisions Required

| # | Question | Options | Decision | ADR |
|---|---------|---------|----------|-----|
| 1 | Auto-fill gaps on health check? | Always, never, flag-gated | Flag-gated (default false) | No ADR needed |

---

## ADRs Written

- [ ] No dedicated ADR required

---

## Sequence Diagrams Written

- [x] [26 — Wiki Compile Flow](../architecture/sequence-diagrams/26-wiki-compile-flow.md) (health check handler shares wiki-compiler service)

---

## Feature Guide Written

- [x] [FOR-wiki-compiler.md](../development/FOR-wiki-compiler.md) (HealthCheckHandler covered in §3 Code Structure)

---

## Testing Plan

| Test Type | Scope | Coverage Target |
|-----------|-------|----------------|
| Unit | Orphan detection query logic | 80% |
| Unit | Stale detection comparison | Must cover |
| Unit | Gap detection threshold | Must cover |
| Unit | Report Markdown rendering | Must cover |
| Integration | Full health check → report filed → kms.embed published | Key path |

---

## Rollout

| Item | Value |
|------|-------|
| Feature flag | `features.wiki.enabled` + `wiki.health.autoFillGaps` for optional auto-fill |
| Requires migration | No |
| Requires seed data | No |
| Dependencies | M17 (kms_wiki_articles table and wiki-compiler service) |
| Rollback plan | Disable `features.wiki.enabled`; health check AMQP consumer stops; existing reports remain |

---

## Linked Resources

- Architecture: [SMART-WIKI-ARCHITECTURE.md](../delivery-plan/SMART-WIKI-ARCHITECTURE.md) §6
