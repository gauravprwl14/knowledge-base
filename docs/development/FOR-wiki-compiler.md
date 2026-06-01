# FOR-wiki-compiler — Wiki Compiler: Article Synthesis, Output Filing, Health Check, ContextMaintainer

## 1. Business Use Case

As a KMS knowledge base grows, raw chunk retrieval becomes unwieldy: an LLM agent querying 200 indexed files must either load all of them (context overflow) or rely on keyword search (misses synthesis). The wiki compiler solves this by synthesising interlinked wiki articles from already-indexed `kms_chunks` — one article per concept or topic — and filing them into a structured `wiki/` directory in the user's Obsidian vault. Articles are then indexed as ordinary `kms_files` with `wiki_source = true`, making them searchable alongside raw content while remaining filterable. The `ContextMaintainer` auto-maintains `wiki/CONTEXT.md` and per-topic `wiki/{topic}/CONTEXT.md` files so any Claude Code session can navigate the full wiki in at most two file reads.

---

## 2. Flow Diagram

```mermaid
sequenceDiagram
    participant MQ as RabbitMQ (kms.wiki.compile)
    participant WC as wiki-compiler (WikiCompileHandler)
    participant CF as ChunkFetcher
    participant DB as PostgreSQL
    participant AS as ArticleSynthesizer
    participant LLM as LLM (Ollama / OpenRouter)
    participant WF as WikiFileWriter
    participant CM as ContextMaintainer
    participant BL as BacklinkRegistrar
    participant EQ as RabbitMQ (kms.embed)

    MQ->>WC: WikiCompileMessage { user_id, topic, force_rebuild }
    WC->>CF: fetch_chunks_for_topic(user_id, topic)
    CF->>DB: SELECT kms_chunks WHERE topic=$1 AND user_id=$2
    DB-->>CF: chunks[]
    CF-->>WC: chunks[]
    WC->>AS: synthesize_concept_article(topic, chunks, wiki_type)
    alt LLM OK
        AS->>LLM: generate(prompt, context=chunks)
        LLM-->>AS: article_markdown
    else LLM timeout
        AS->>AS: template_fallback(topic, chunks)
    end
    AS-->>WC: article_markdown
    WC->>WF: write_article(topic, slug, frontmatter, article_markdown)
    WF-->>WC: file_path
    WC->>DB: UPSERT kms_wiki_articles
    WC->>DB: INSERT kms_files (wiki_source=true)
    WC->>BL: register(wiki_synthesis backlinks)
    BL->>DB: INSERT kms_backlinks ON CONFLICT DO NOTHING
    WC->>CM: rebuild_topic_context(topic) + rebuild_root_context()
    CM->>FS: write wiki/{topic}/CONTEXT.md and wiki/CONTEXT.md
    WC->>EQ: publish FileDiscoveredMessage
    WC->>MQ: ack()
```

---

## 3. Code Structure

| File | Responsibility |
|------|---------------|
| `services/wiki-compiler/app/handlers/wiki_compile_handler.py` | AMQP consumer for `kms.wiki.compile`; orchestrates the full compile pipeline |
| `services/wiki-compiler/app/handlers/health_check_handler.py` | AMQP consumer for `kms.wiki.health`; runs orphan/stale/gap/consistency analysis |
| `services/wiki-compiler/app/services/chunk_fetcher.py` | Fetches `kms_chunks` from PostgreSQL for a given topic and user |
| `services/wiki-compiler/app/services/article_synthesizer.py` | Calls LLM to synthesise article Markdown; falls back to template on timeout |
| `services/wiki-compiler/app/services/wiki_file_writer.py` | Writes `.md` files with YAML frontmatter to `wiki/{topic}/{slug}.md` (atomic) |
| `services/wiki-compiler/app/services/context_maintainer.py` | Rebuilds `wiki/CONTEXT.md` (L1) and `wiki/{topic}/CONTEXT.md` (L2) after each write |
| `services/wiki-compiler/app/services/backlink_extractor.py` | Extracts `[[wikilink]]` cross-references from article body text |
| `services/wiki-compiler/app/services/output_filer.py` | Files LLM-generated outputs (Marp, PNG, reports) into `wiki/outputs/` |
| `services/wiki-compiler/app/services/backlink_registrar.py` | Inserts rows into `kms_backlinks` via asyncpg; idempotent via `ON CONFLICT DO NOTHING` |
| `services/wiki-compiler/app/models/messages.py` | `WikiCompileMessage`, `WikiHealthMessage` Pydantic models |
| `services/wiki-compiler/app/config.py` | Env var config: `WIKI_OUTPUT_PATH`, `WIKI_3LAYER_THRESHOLD`, `LLM_PROVIDER`, etc. |
| `services/wiki-compiler/app/main.py` | FastAPI lifespan, OTel setup, AMQP connection bootstrap |

---

## 4. Key Methods

| Method | Description | Signature |
|--------|-------------|-----------|
| `ChunkFetcher.fetch_chunks_for_topic` | Fetch all `kms_chunks` rows for a topic | `async fetch_chunks_for_topic(user_id: str, topic: str) -> list[ChunkRow]` |
| `ArticleSynthesizer.synthesize_concept_article` | Call LLM to synthesise a concept article; template fallback on timeout | `async synthesize_concept_article(topic: str, chunks: list[ChunkRow], wiki_type: str) -> str` |
| `WikiFileWriter.write_article` | Write `.md` file atomically (temp+rename) with YAML frontmatter | `async write_article(topic: str, slug: str, frontmatter: dict, body: str) -> Path` |
| `ContextMaintainer.rebuild_topic_context` | Regenerate `wiki/{topic}/CONTEXT.md` from DB | `async rebuild_topic_context(topic: str) -> None` |
| `ContextMaintainer.rebuild_root_context` | Regenerate `wiki/CONTEXT.md`; topic-map if > threshold, flat list otherwise | `async rebuild_root_context() -> None` |
| `BacklinkExtractor.extract_wikilinks` | Parse `[[slug]]` wikilinks from article body | `extract_wikilinks(body: str) -> list[str]` |
| `BacklinkRegistrar.register` | Insert `kms_backlinks` row; idempotent | `async register(source_file_id: str, target_file_id: str, link_type: str, user_id: str, metadata: dict | None = None) -> None` |
| `OutputFiler.file` | File a generated output into `wiki/outputs/{output_type}/` | `async file(content: str, output_type: str, source_article_slugs: list[str], title: str) -> Path` |

---

## 5. Error Cases

| Error Code | Description | Handling |
|------------|-------------|---------|
| `KBWWK0001` | `ChunkFetchError` — PostgreSQL unavailable | `nack(requeue=True)` — retried with backoff |
| `KBWWK0002` | Empty chunks for topic | Log warning + `ack()` — no article generated; not an error |
| `KBWWK0003` | `LLMTimeoutError` — LLM did not respond within 30 s | Template fallback — article generated without LLM; compilation continues |
| `KBWWK0004` | `WikiFileError` — disk write permission denied | `KMSWikiError(retryable=True)` → `nack(requeue=True)` |
| `KBWWK0005` | `BacklinkRegistrationError` — DB INSERT failed | `nack(requeue=True)` if transient; `reject()` if constraint violation (non-retryable) |
| `KBWWK0006` | `ContextMaintainerError` — CONTEXT.md write failed | Log error + continue — CONTEXT files are rebuilt on next compile; article is still filed |
| `KBWWK0007` | `TranscriptFileError` — Drive upload or local write failed | `retryable=True` for transient network; `retryable=False` for permission denial |

---

## 6. Configuration

| Env Var | Description | Default |
|---------|-------------|---------|
| `WIKI_OUTPUT_PATH` | Absolute path to wiki output directory | `wiki/` (relative to vault root) |
| `WIKI_3LAYER_THRESHOLD` | Article count above which L2 CONTEXT.md files are created | `50` |
| `WIKI_LLM_PROVIDER` | `ollama` or `openrouter` — `inherit` uses root LLM config | `inherit` |
| `WIKI_LLM_TIMEOUT_SECONDS` | Seconds before LLM call is abandoned and template fallback activates | `30` |
| `WIKI_AUTO_TRIGGER_THRESHOLD` | New files per topic before auto-compile triggers | `5` |
| `TRANSCRIPT_WRITEBACK_ENABLED` | Write Whisper transcripts back to Drive/local filesystem | `true` |
| `TRANSCRIPT_WRITEBACK_TO_DRIVE` | Enable writeback for Google Drive sources | `true` |
| `TRANSCRIPT_WRITEBACK_TO_LOCAL` | Enable writeback for local/Obsidian sources | `true` |
| `WIKI_HEALTH_AUTO_FILL_GAPS` | Auto-trigger `/wiki-compile` for gap topics found during health check | `false` |
| `AMQP_URL` | RabbitMQ connection URL | `amqp://guest:guest@localhost:5672/` |
| `DATABASE_URL` | PostgreSQL DSN | `postgresql://...` |
| `OTEL_ENABLED` | Enable OpenTelemetry tracing | `true` |
