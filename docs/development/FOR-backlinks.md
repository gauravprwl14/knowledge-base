# FOR-backlinks — Backlinks: kms_backlinks Table, Transcript Writeback, Wiki Synthesis Tracing

## 1. Business Use Case

The KMS indexes thousands of files across sources, but without explicit relationships between files, navigating related content requires full-text search with no guarantee of finding connected items. Backlinks solve this by storing typed, queryable relationships between `kms_files` rows in the `kms_backlinks` table. Three use cases drive the initial implementation: (1) transcript writeback — linking a video file to its generated transcript file so users can find both together; (2) wiki synthesis tracing — linking a wiki article to the source files it was compiled from, enabling health checks to detect stale articles when sources are updated; (3) Obsidian wikilink registration — parsing `[[wikilinks]]` from wiki article bodies and storing the cross-reference as a `kms_backlinks` row, which populates the Obsidian-style relationship graph.

---

## 2. Flow Diagram

```mermaid
sequenceDiagram
    participant EH as embed-worker (EmbedHandler)
    participant TF as TranscriptFiler
    participant BL as BacklinkRegistrar
    participant DB as PostgreSQL (kms_backlinks)
    participant WC as wiki-compiler (WikiCompileHandler)
    participant BE as BacklinkExtractor
    participant MQ as RabbitMQ (kms.embed)

    Note over EH,DB: Transcript writeback flow
    EH->>TF: file_transcript(msg, transcript_text)
    TF->>TF: write {stem}-transcript.md to Drive or local
    TF->>DB: INSERT kms_files (transcript_file_id)
    TF->>BL: register(video_file_id, transcript_file_id, link_type='transcript')
    BL->>DB: INSERT kms_backlinks ON CONFLICT DO NOTHING
    TF->>MQ: FileDiscoveredMessage { transcript_file_id }

    Note over WC,DB: Wiki synthesis backlink registration
    WC->>WC: synthesize_concept_article(topic, chunks)
    WC->>DB: INSERT kms_files (wiki_file_id, wiki_source=true)
    WC->>BE: extract_wikilinks(article_body)
    BE-->>WC: ["rag-pipeline", "bge-m3-embedding-model"]
    loop For each source_file_id in chunks
        WC->>BL: register(wiki_file_id, source_file_id, link_type='wiki_synthesis')
        BL->>DB: INSERT kms_backlinks ON CONFLICT DO NOTHING
    end
    loop For each wikilink slug
        WC->>DB: SELECT id FROM kms_files WHERE slug=$1
        WC->>BL: register(wiki_file_id, linked_file_id, link_type='obsidian_wikilink')
        BL->>DB: INSERT kms_backlinks ON CONFLICT DO NOTHING
    end
```

---

## 3. Code Structure

| File | Responsibility |
|------|---------------|
| `services/embed-worker/app/services/transcript_filer.py` | Writes Whisper transcript as `.md` file back to Drive or local filesystem; registers `transcript` backlink |
| `services/embed-worker/app/connectors/google_drive_uploader.py` | Uploads transcript file to Google Drive using stored OAuth2 credentials (write counterpart to `google_drive_downloader.py`) |
| `services/embed-worker/app/services/backlink_registrar.py` | Inserts `kms_backlinks` rows via asyncpg; `ON CONFLICT DO NOTHING` ensures idempotency |
| `services/wiki-compiler/app/services/backlink_extractor.py` | Parses `[[wikilink]]` patterns from wiki article Markdown bodies |
| `services/wiki-compiler/app/services/backlink_registrar.py` | Same `BacklinkRegistrar` pattern as embed-worker; used for `wiki_synthesis` and `obsidian_wikilink` link types |
| `kms-api/prisma/schema.prisma` | `KmsBacklink` Prisma model — `KmsFile.backlinksAsSource`, `KmsFile.backlinksAsTarget` relations |

**`kms_backlinks` table DDL** (from migration `NNNN_add_kms_backlinks.sql`):

```sql
CREATE TABLE kms_backlinks (
  id               UUID         PRIMARY KEY DEFAULT gen_random_uuid(),
  source_file_id   UUID         NOT NULL REFERENCES kms_files(id) ON DELETE CASCADE,
  target_file_id   UUID         NOT NULL REFERENCES kms_files(id) ON DELETE CASCADE,
  user_id          UUID         NOT NULL,
  link_type        VARCHAR(50)  NOT NULL,
  metadata         JSONB        NOT NULL DEFAULT '{}',
  created_at       TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
  CONSTRAINT kms_backlinks_unique UNIQUE (source_file_id, target_file_id, link_type)
);
```

**`link_type` values:**

| Value | Source → Target | Created by |
|-------|----------------|-----------|
| `transcript` | video `kms_file` → transcript `kms_file` | `TranscriptFiler` |
| `wiki_synthesis` | wiki article `kms_file` → source chunk `kms_file` | `WikiCompileHandler` |
| `obsidian_wikilink` | wiki article `kms_file` → referenced article `kms_file` | `WikiCompileHandler` via `BacklinkExtractor` |
| `auto_concept` | any `kms_file` → any `kms_file` | `graph-worker` (strong entity co-occurrence) |

---

## 4. Key Methods

| Method | Description | Signature |
|--------|-------------|-----------|
| `BacklinkRegistrar.register` | Insert a `kms_backlinks` row; idempotent via `ON CONFLICT DO NOTHING` | `async register(source_file_id: str, target_file_id: str, link_type: str, user_id: str, metadata: dict \| None = None) -> None` |
| `BacklinkExtractor.extract_wikilinks` | Parse `[[slug]]` patterns from Markdown body text | `extract_wikilinks(body: str) -> list[str]` |
| `TranscriptFiler.file_transcript` | Write transcript `.md` file to origin storage + register `transcript` backlink | `async file_transcript(msg: FileDiscoveredMessage, transcript_text: str, transcript_file_id: str) -> None` |
| `GoogleDriveUploader.upload` | Upload file content to a Drive folder; return Drive file ID | `async upload(parent_folder_id: str, filename: str, content: str, mime_type: str = "text/markdown") -> str` |

---

## 5. Error Cases

| Error Code | Description | Handling |
|------------|-------------|---------|
| `KBWWK0005` | `BacklinkRegistrationError` — asyncpg INSERT failed (transient) | `nack(requeue=True)` |
| `KBWWK0007` | `TranscriptFileError` — Drive upload failed (permission) | `retryable=False` → log + skip writeback; transcript still in `kms_chunks` |
| `KBWWK0007` | `TranscriptFileError` — Drive upload failed (network) | `retryable=True` → `nack(requeue=True)` |
| Duplicate backlink | Same `(source_file_id, target_file_id, link_type)` inserted twice | `ON CONFLICT DO NOTHING` — silently ignored; idempotent |
| Missing target file | Wikilink slug references a file not in `kms_files` | Log warning + skip — backlink not registered; not a failure |

---

## 6. Configuration

| Env Var | Description | Default |
|---------|-------------|---------|
| `TRANSCRIPT_WRITEBACK_ENABLED` | Enable writing Whisper transcripts back to origin storage | `true` |
| `TRANSCRIPT_WRITEBACK_TO_DRIVE` | Enable writeback for Google Drive sources | `true` |
| `TRANSCRIPT_WRITEBACK_TO_LOCAL` | Enable writeback for local and Obsidian sources | `true` |
| `TRANSCRIPT_FORMAT` | Output format for transcript files | `markdown` |
| `GOOGLE_CLIENT_ID` | OAuth2 client ID for Drive uploader | (required for Drive writeback) |
| `GOOGLE_CLIENT_SECRET` | OAuth2 client secret for Drive uploader | (required for Drive writeback) |
| `BACKLINK_BATCH_SIZE` | Max backlinks registered in a single DB transaction | `100` |
| `DATABASE_URL` | PostgreSQL DSN for asyncpg pool | `postgresql://...` |
