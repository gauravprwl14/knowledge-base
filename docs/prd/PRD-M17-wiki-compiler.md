# PRD: M17 — Wiki Compiler

## Status

`Draft`

**Created**: 2026-04-04
**Author**: Architecture
**Depends on**: M04 (Embedding Pipeline), M08 (Transcription), M09 (Knowledge Graph)

---

## Business Context

As the KMS knowledge base grows past dozens of files, raw chunk retrieval becomes insufficient for navigation and synthesis. Users and LLM agents need pre-compiled, interconnected wiki articles that summarise topics, surface relationships, and provide fast orientation without loading every source file. The wiki compiler synthesises these articles automatically from already-indexed `kms_chunks`, writes them as searchable Markdown files into the user's Obsidian vault, and keeps them indexed alongside raw content — without ever modifying the source files that produced them.

---

## User Stories

| As a... | I want to... | So that... |
|---------|-------------|-----------|
| Knowledge worker | Trigger `/wiki-compile rag` | I get a structured article summarising everything indexed on the RAG topic |
| LLM agent | Query `wiki/CONTEXT.md` for a topic map | I can orient to a 50-article wiki without loading every file |
| Developer | Know a wiki article is synthetic | I can filter `WHERE wiki_source = false` to only see raw user content |
| Admin | Re-compile after new files are indexed | Articles stay current as the knowledge base grows |

---

## Scope

**In scope:**
- New `services/wiki-compiler/` Python AMQP consumer service
- Article types: `concept`, `summary`, `topic_overview`, `backlink_index`
- LLM integration: Ollama (local) and OpenRouter (remote) via provider abstraction
- Template fallback for LLM timeout (deterministic article from chunk metadata)
- `kms_wiki_articles` table (INSERT/UPSERT by `(user_id, slug)`)
- Wiki file writing with YAML frontmatter to configured `wiki.outputPath`
- `kms_files` row creation for each wiki article with `wiki_source = true`
- Publishing new wiki file to `kms.embed` queue after synthesis
- `ContextMaintainer` service: auto-maintains `wiki/CONTEXT.md` (L1) and `wiki/{topic}/CONTEXT.md` (L2)
- On-demand trigger via AMQP message on `kms.wiki.compile` queue
- Auto-trigger from `kms-api` when topic file count exceeds `wiki.autoTriggerThreshold`

**Out of scope:**
- Web UI for wiki browsing (M11)
- Manual human editing of wiki articles (write at your own risk — re-compilation overwrites)
- Translation or multi-language synthesis
- Wiki article deletion (handled by removing the `kms_wiki_articles` row via API)

---

## Functional Requirements

| ID | Requirement | Priority |
|----|-------------|----------|
| FR-01 | `wiki-compiler` consumes `kms.wiki.compile` AMQP queue with `WikiCompileMessage { user_id, topic?, force_rebuild? }` | Must |
| FR-02 | `ChunkFetcher.fetch_chunks_for_topic()` queries PostgreSQL `kms_chunks` and Qdrant for all chunks matching the topic | Must |
| FR-03 | `ArticleSynthesizer.synthesize_concept_article()` calls LLM with chunk context and structured prompt | Must |
| FR-04 | LLM timeout (> 30 s) falls back to deterministic template article from chunk metadata | Must |
| FR-05 | `WikiFileWriter.write_article()` writes `.md` file with YAML frontmatter to `{wiki.outputPath}/{topic}/{slug}.md` | Must |
| FR-06 | UPSERT into `kms_wiki_articles` keyed by `(user_id, slug)` — re-compilation is idempotent | Must |
| FR-07 | INSERT into `kms_files` with `wiki_source = true` and publish `FileDiscoveredMessage` to `kms.embed` | Must |
| FR-08 | `ContextMaintainer.rebuild_topic_context()` updates `wiki/{topic}/CONTEXT.md` (L2) after each article write | Must |
| FR-09 | `ContextMaintainer.rebuild_root_context()` updates `wiki/CONTEXT.md` (L1) when total articles > `wiki.3layerThreshold` | Should |
| FR-10 | `wiki-compiler` also consumes `kms.wiki.health` queue for health check jobs (see PRD-M20) | Should |
| FR-11 | All article backlinks registered in `kms_backlinks` with `link_type = 'wiki_synthesis'` | Must |
| FR-12 | `wiki-compiler` emits OTel spans for each synthesis step; structured logs on every significant event | Must |

---

## Non-Functional Requirements

| Concern | Requirement |
|---------|-------------|
| Synthesis latency | p95 article synthesis < 30 s (Ollama local); p95 < 10 s (OpenRouter) |
| Idempotency | Re-compiling the same topic produces identical frontmatter slug; file is overwritten safely |
| Isolation | Wiki compiler never reads or writes existing `kms_files` rows with `wiki_source = false` |
| Resilience | LLM failure → template fallback; chunk fetch empty → skip with log; `nack(requeue=True)` for transient errors |
| Coverage | Unit tests ≥ 80% on all new Python modules |

---

## Data Model Changes

```sql
-- New table: kms_wiki_articles
CREATE TABLE kms_wiki_articles (
  id              UUID         PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id         UUID         NOT NULL,
  slug            VARCHAR(255) NOT NULL,
  topic           VARCHAR(255) NOT NULL,
  wiki_type       VARCHAR(50)  NOT NULL,
  -- wiki_type: 'concept' | 'summary' | 'topic_overview' | 'backlink_index' | 'health_report'
  file_id         UUID         REFERENCES kms_files(id) ON DELETE SET NULL,
  source_file_ids UUID[]       NOT NULL DEFAULT '{}',
  summary         TEXT,
  generated_at    TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
  stale           BOOLEAN      NOT NULL DEFAULT false,
  CONSTRAINT kms_wiki_articles_unique UNIQUE (user_id, slug)
);

CREATE INDEX idx_kms_wiki_articles_user_topic ON kms_wiki_articles(user_id, topic);
CREATE INDEX idx_kms_wiki_articles_stale      ON kms_wiki_articles(user_id, stale) WHERE stale = true;

-- New column: kms_files.wiki_source
ALTER TABLE kms_files
  ADD COLUMN wiki_source BOOLEAN NOT NULL DEFAULT false;

CREATE INDEX idx_kms_files_wiki_source ON kms_files(user_id) WHERE wiki_source = true;

-- New table: kms_backlinks (shared with M18, M21)
CREATE TABLE kms_backlinks (
  id               UUID         PRIMARY KEY DEFAULT gen_random_uuid(),
  source_file_id   UUID         NOT NULL REFERENCES kms_files(id) ON DELETE CASCADE,
  target_file_id   UUID         NOT NULL REFERENCES kms_files(id) ON DELETE CASCADE,
  user_id          UUID         NOT NULL,
  link_type        VARCHAR(50)  NOT NULL,
  -- link_type: 'transcript' | 'wiki_synthesis' | 'obsidian_wikilink' | 'auto_concept'
  metadata         JSONB        NOT NULL DEFAULT '{}',
  created_at       TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
  CONSTRAINT kms_backlinks_unique UNIQUE (source_file_id, target_file_id, link_type)
);
```

---

## API Contract

No new REST endpoints. The wiki compiler is triggered exclusively via AMQP.

| Queue | Message | Direction |
|-------|---------|-----------|
| `kms.wiki.compile` | `WikiCompileMessage { user_id, topic?, force_rebuild? }` | consumed by wiki-compiler |
| `kms.embed` | `FileDiscoveredMessage` | published by wiki-compiler after article write |

---

## Flow Diagram

```mermaid
sequenceDiagram
    autonumber
    participant CC as Claude Code (/wiki-compile)
    participant API as kms-api
    participant MQ as RabbitMQ (kms.wiki.compile)
    participant WC as wiki-compiler
    participant DB as PostgreSQL (kms_chunks, kms_wiki_articles)
    participant LLM as LLM (Ollama / OpenRouter)
    participant FS as File System (wiki/)
    participant EQ as RabbitMQ (kms.embed)

    CC->>API: POST /api/v1/wiki/compile { topic }
    API->>MQ: publish WikiCompileMessage { user_id, topic }
    MQ-->>WC: consume WikiCompileMessage
    WC->>DB: ChunkFetcher.fetch_chunks_for_topic(topic)
    DB-->>WC: chunks[]
    WC->>LLM: ArticleSynthesizer.synthesize(chunks, wiki_type)
    alt LLM responds within 30 s
        LLM-->>WC: article_markdown
    else LLM timeout
        WC->>WC: template_fallback(chunks)
    end
    WC->>FS: WikiFileWriter.write_article(slug, markdown)
    WC->>DB: UPSERT kms_wiki_articles
    WC->>DB: INSERT kms_files (wiki_source=true)
    WC->>DB: INSERT kms_backlinks (link_type='wiki_synthesis')
    WC->>DB: ContextMaintainer.rebuild_topic_context(topic)
    WC->>EQ: publish FileDiscoveredMessage (wiki article)
    WC->>MQ: ack()
```

---

## Decisions Required

| # | Question | Options | Decision | ADR |
|---|---------|---------|----------|-----|
| 1 | Push (AMQP) vs pull (cron) trigger | AMQP consumer, cron job | AMQP push | ADR-0037 |
| 2 | LLM provider strategy | Ollama-only, OpenRouter-only, abstracted | Abstracted with fallback | ADR-0026 (existing) |

---

## ADRs Written

- [x] [ADR-0037: Wiki Compiler Architecture — AMQP push trigger](../architecture/decisions/0037-wiki-compiler-architecture.md)

---

## Sequence Diagrams Written

- [x] [26 — Wiki Compile Flow](../architecture/sequence-diagrams/26-wiki-compile-flow.md)

---

## Feature Guide Written

- [x] [FOR-wiki-compiler.md](../development/FOR-wiki-compiler.md)

---

## Testing Plan

| Test Type | Scope | Coverage Target |
|-----------|-------|----------------|
| Unit | `ChunkFetcher`, `ArticleSynthesizer`, `WikiFileWriter`, `ContextMaintainer` | 80% |
| Unit | LLM timeout → template fallback branch | Must cover |
| Integration | AMQP consume → DB UPSERT → file write | Key paths |
| Integration | `kms.embed` message published after article write | Must cover |
| E2E | `/wiki-compile rag` → article appears in GET /files with wiki_source=true | Happy path |

---

## Rollout

| Item | Value |
|------|-------|
| Feature flag | `.kms/config.json` → `features.wiki.enabled` |
| Requires migration | Yes — `kms_wiki_articles`, `kms_files.wiki_source`, `kms_backlinks` |
| Requires seed data | No |
| Dependencies | M04 (chunks must be indexed), M08 (transcript backlinks), M09 (graph optional) |
| Rollback plan | Set `features.wiki.enabled = false`; wiki-compiler stops consuming; existing wiki articles remain in DB but no new ones generated |

---

## Linked Resources

- Architecture: [SMART-WIKI-ARCHITECTURE.md](../delivery-plan/SMART-WIKI-ARCHITECTURE.md) §2
- Feature guide: [FOR-wiki-compiler.md](../development/FOR-wiki-compiler.md)
