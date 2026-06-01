# Flow: Wiki Compile Flow

## Overview

When a `/wiki-compile` Claude Code skill is invoked (or when kms-api auto-triggers after N new files), a `WikiCompileMessage` is published to `kms.wiki.compile`. The `wiki-compiler` service synthesises wiki articles from already-indexed `kms_chunks`, writes them to the wiki output directory, registers backlinks, updates CONTEXT.md files, and publishes the new wiki file to `kms.embed` for indexing.

## Sequence Diagram

```mermaid
sequenceDiagram
    autonumber
    participant CC as Claude Code (/wiki-compile)
    participant API as kms-api
    participant MQ as RabbitMQ (kms.wiki.compile)
    participant WC as wiki-compiler (WikiCompileHandler)
    participant CF as ChunkFetcher
    participant DB as PostgreSQL
    participant AS as ArticleSynthesizer
    participant LLM as LLM (Ollama / OpenRouter)
    participant WF as WikiFileWriter
    participant FS as File System (wiki/)
    participant CM as ContextMaintainer
    participant BL as BacklinkRegistrar
    participant EQ as RabbitMQ (kms.embed)
    participant EW as embed-worker

    CC->>API: POST /api/v1/wiki/compile { topic }
    API->>MQ: publish WikiCompileMessage { user_id, topic, force_rebuild=false }
    MQ-->>WC: consume WikiCompileMessage

    WC->>CF: fetch_chunks_for_topic(user_id, topic)
    CF->>DB: SELECT kms_chunks JOIN kms_files WHERE topic=$1 AND user_id=$2
    DB-->>CF: chunks[]
    CF-->>WC: chunks[]

    alt chunks is empty
        WC->>WC: log warning "no chunks for topic — skip"
        WC->>MQ: ack()
    else chunks available

        WC->>AS: synthesize_concept_article(topic, chunks, wiki_type)

        alt LLM responds within 30 s
            AS->>LLM: POST /generate { prompt, context=chunks }
            LLM-->>AS: article_markdown
        else LLM timeout / unavailable
            AS->>AS: template_fallback(topic, chunks)
            Note over AS: Deterministic article from chunk metadata<br/>No LLM — always succeeds
        end

        AS-->>WC: article_markdown

        WC->>WF: write_article(topic, slug, frontmatter, article_markdown)
        WF->>FS: write wiki/{topic}/{slug}.md (atomic temp+rename)
        FS-->>WF: ok
        WF-->>WC: file_path

        WC->>DB: UPSERT kms_wiki_articles (user_id, slug) ON CONFLICT UPDATE
        WC->>DB: INSERT kms_files (wiki_source=true, path=file_path)
        DB-->>WC: { file_id }

        WC->>BL: register(source_file_id=wiki_file_id, target_file_id=chunk_file_id, link_type='wiki_synthesis')
        BL->>DB: INSERT kms_backlinks ON CONFLICT DO NOTHING
        DB-->>BL: ok

        WC->>CM: rebuild_topic_context(topic)
        CM->>DB: SELECT slug, generated_at, summary, backlink_count FROM kms_wiki_articles WHERE topic=$1
        DB-->>CM: article rows
        CM->>FS: write wiki/{topic}/CONTEXT.md (atomic)

        WC->>CM: rebuild_root_context()
        CM->>DB: SELECT topic, COUNT(*), MAX(generated_at) FROM kms_wiki_articles GROUP BY topic
        DB-->>CM: topic summary rows
        CM->>FS: write wiki/CONTEXT.md (topic map or flat list based on threshold)

        WC->>EQ: publish FileDiscoveredMessage { file_id, path, mime_type=text/markdown }
        EQ-->>EW: consume FileDiscoveredMessage
        EW->>EW: extract + chunk + embed wiki article
        EW-->>EQ: ack()

        WC->>MQ: ack()
    end
```

## Error Flows

| Step | Failure | Handling |
|------|---------|---------|
| Chunk fetch empty | No indexed chunks for topic | Log warning + ack (skip compilation) |
| LLM timeout (> 30 s) | LLM unavailable or slow | Template fallback — deterministic article from chunk metadata |
| File write permission error | `wiki/` not writable | `KMSWikiError(retryable=True)` → `nack(requeue=True)` |
| DB UPSERT fails | PostgreSQL unavailable | `nack(requeue=True)` — retried with backoff |
| kms.embed publish fails | RabbitMQ unavailable | `nack(requeue=True)` |

## Dependencies

- `RabbitMQ`: `kms.wiki.compile` queue (input), `kms.embed` queue (output)
- `PostgreSQL`: `kms_chunks`, `kms_wiki_articles`, `kms_files`, `kms_backlinks` tables
- `LLM provider`: Ollama (local) or OpenRouter (remote) — optional; template fallback always available
- `File System`: configured `WIKI_OUTPUT_PATH` directory
