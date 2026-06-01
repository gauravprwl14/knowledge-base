# Smart Wiki Architecture & Implementation Plan

**Version**: 1.0  
**Date**: 2026-04-04  
**Status**: Draft — Ready for Engineering Review  
**Author**: Architecture (based on existing system audit)

---

## Table of Contents

1. [Executive Summary](#1-executive-summary)
2. [Smart Wiki — Architecture](#2-smart-wiki--architecture)
   - 2.1 What It Is
   - 2.2 Wiki Article Structure
   - 2.3 Three-Layer Wiki CONTEXT System
   - 2.4 Wiki Compiler Trigger Modes
   - 2.5 Non-Destructive Guarantee
3. [Transcript → Drive → Backlink Flow](#3-transcript--drive--backlink-flow)
4. [Enhanced Search — Multi-Approach Combination](#4-enhanced-search--multi-approach-combination)
5. [Content Diversity — Gap Completion](#5-content-diversity--gap-completion)
6. [Wiki Health Check](#6-wiki-health-check)
7. [New Database Schema (Additive Only)](#7-new-database-schema-additive-only)
8. [New Feature Flags](#8-new-feature-flags)
9. [New Services and Skills Required](#9-new-services-and-skills-required)
10. [Implementation Sequence (Phased)](#10-implementation-sequence-phased)

---

## 1. Executive Summary

This document describes the next evolution of the Knowledge Base System (KMS). It builds exclusively on what already exists — no rebuilding of working pipelines. The six capability areas below are additive layers on top of the current foundation.

- **Smart Wiki Compiler**: A new `services/wiki-compiler/` Python AMQP consumer reads already-indexed `kms_chunks` from Qdrant/PostgreSQL, synthesises wiki articles using an LLM, and writes them as `.md` files back into the user's Obsidian vault or local source. Wiki articles are stored as `kms_files` entries with `wiki_source = true` — they are fully separated from raw user content and never modify existing records.
- **Transcript Write-Back**: The existing voice-app transcribes audio/video via Whisper. The gap is that the transcript never returns to Drive/Obsidian and no explicit backlink exists between transcript and source video. A new `TranscriptFiler` module in `services/embed-worker/` closes this loop: it writes the transcript as `{video-name}-transcript.md` back to Drive (or local) and registers a `kms_backlinks` row.
- **BGE-M3 Sparse Vectors**: The existing `EmbeddingService` in `services/embed-worker/app/services/embedding_service.py` only uses BGE-M3's dense output. The model also produces sparse (SPLADE-style) vectors. Extracting and storing these as a second named vector in Qdrant — and querying them in parallel during search — produces better recall for exact-term queries without touching the existing dense pipeline.
- **Cross-Encoder Reranking + Graph Expansion**: The `search-api` already has a three-stage pipeline (BM25 → Semantic → RRF in `search.service.ts`). Extending it with a cross-encoder reranker (`ms-marco-MiniLM-L-6-v2`), graph-neighbor expansion via the already-built `graph-worker` Neo4j data, and MMR diversity reranking after RRF gives a genuinely excellent search experience.
- **Content Diversity Gaps**: Eight MIME extractors already exist in `services/embed-worker/app/extractors/`. The gaps are: code files (no `CodeExtractor`), PDF tables (pdfminer loses table structure), XLSX row context (cells joined without semantic framing), and images that contain no text (Tesseract returns empty; a vision model is needed for descriptions).
- **Wiki Health Check**: A `/wiki-health-check` Claude Code skill periodically audits the wiki for orphan articles, stale synthesis, topic gaps, and consistency conflicts, filing a `health-report-{date}.md` back into the wiki directory.

---

## 2. Smart Wiki — Architecture

### 2.1 What It Is

The Smart Wiki is a **synthesis layer** — not an ingest layer. It does not scan files, download content from Drive, or run Whisper. All of that already happens via the existing scan-worker → content-worker → embed-worker pipeline.

The wiki compiler's only job is to:
1. Read already-indexed `kms_chunks` from Qdrant and PostgreSQL (via the `kms_chunks` table).
2. Call an LLM to synthesise a wiki article from those chunks.
3. Write the resulting `.md` file to the configured wiki output path.
4. Insert a `kms_wiki_articles` row and publish the new file to the `kms.embed` queue so it gets indexed like any other file.

This means wiki articles become searchable alongside raw content, but are always filterable as `wiki_source = true`.

### 2.2 Wiki Article Structure

Every wiki article is a Markdown file with YAML frontmatter. The frontmatter is machine-written by the wiki compiler and must not be hand-edited.

```markdown
---
wiki_type: concept | summary | backlink_index | topic_overview
topic: "RAG Pipeline"
slug: "rag-pipeline"
source_files:
  - "550e8400-e29b-41d4-a716-446655440000"
  - "6ba7b810-9dad-11d1-80b4-00c04fd430c8"
backlinks:
  - "bge-m3-embedding-model"
  - "qdrant-vector-store"
generated_at: "2026-04-04T10:30:00Z"
summary: "End-to-end RAG pipeline combining BM25, dense vector retrieval, and RRF fusion."
tags:
  - "rag"
  - "search"
  - "embeddings"
---

# RAG Pipeline

[Article body generated by LLM from synthesised kms_chunks...]
```

**`wiki_type` values and their meaning:**

| wiki_type | Description |
|-----------|-------------|
| `concept` | Deep-dive on a single concept (e.g. "BGE-M3 embedding model") |
| `summary` | Condensed overview of a single source file (e.g. a long PDF) |
| `topic_overview` | Broad synthesis across all files on a topic (e.g. "search architecture") |
| `backlink_index` | Auto-generated index of all files related to a concept (no LLM, pure metadata) |
| `health_report` | Output from `/wiki-health-check` — filed into wiki/ for Obsidian visibility |

### 2.3 Three-Layer Wiki CONTEXT System

When the wiki grows beyond ~50 articles, navigating it in Claude Code sessions requires a structured CONTEXT hierarchy. The wiki compiler auto-maintains this hierarchy — no human edits these files.

```
wiki/
├── CONTEXT.md                          ← L1: topic map
├── rag/
│   ├── CONTEXT.md                      ← L2: article index for "rag" topic
│   ├── rag-pipeline.md                 ← L3: full article
│   └── tiered-retrieval.md             ← L3: full article
├── embeddings/
│   ├── CONTEXT.md
│   ├── bge-m3-embedding-model.md
│   └── sparse-vectors.md
└── health-reports/
    └── health-report-2026-04-04.md
```

**L1 — `wiki/CONTEXT.md`** (auto-maintained by wiki compiler):

```markdown
# Wiki — Topic Map

| Topic | Articles | Last Updated | Summary |
|-------|----------|--------------|---------|
| rag | 4 | 2026-04-04 | RAG pipeline, retrieval tiers, reranking, context compression |
| embeddings | 3 | 2026-04-03 | BGE-M3 dense/sparse vectors, chunking strategy |
| search | 5 | 2026-04-02 | BM25, Qdrant, RRF fusion, graph expansion |
```

**L2 — `wiki/{topic}/CONTEXT.md`** (auto-maintained per topic):

```markdown
# Wiki — RAG Topic Index

| Article | Generated | Summary | Backlink Count |
|---------|-----------|---------|----------------|
| [rag-pipeline.md](./rag-pipeline.md) | 2026-04-04 | End-to-end RAG pipeline combining BM25, dense retrieval, and RRF | 3 |
| [tiered-retrieval.md](./tiered-retrieval.md) | 2026-04-03 | 5-tier search strategy from Redis cache to LLM generation | 2 |
```

**L3 — `wiki/{topic}/{slug}.md`**: Full articles as described in §2.2.

**CONTEXT auto-maintenance logic** (inside `wiki_compiler/app/services/context_maintainer.py`):
- After every article write, re-compute L2 CONTEXT for the affected topic.
- After every L2 update, re-compute L1 CONTEXT.
- Both are pure Python string operations — no LLM call required for CONTEXT maintenance.
- Triggered when `features.wiki["3layerThreshold"]` (default: 50 articles) is exceeded.

### 2.4 Wiki Compiler Trigger Modes

**Mode 1 — On-demand via Claude Code skill (`/wiki-compile`)**:
- User runs `/wiki-compile` or `/wiki-compile rag` to compile all articles or a specific topic.
- Skill publishes an AMQP message to `kms.wiki.compile` queue with payload `{ user_id, topic?, force_rebuild? }`.
- `wiki-compiler` service picks it up, queries Qdrant + PostgreSQL, generates articles, writes files.

**Mode 2 — Auto-trigger after N new files indexed**:
- After each `kms.embed` completion, `kms-api` checks whether the source topic has accumulated `features.wiki.autoTriggerThreshold` (default: 5) new files since the last wiki compilation.
- If threshold exceeded: publish `kms.wiki.compile` message automatically.
- Check lives in `kms-api/src/modules/files/files.service.ts` inside the `afterEmbedComplete()` hook (new private method).

**Mode 3 — Health check via `/wiki-health-check` skill**:
- Described in §6. Produces a report rather than synthesising new articles.

### 2.5 Non-Destructive Guarantee

The following invariants must hold at all times:

1. **`kms_files` raw rows are never modified** by the wiki compiler. It only INSERTs new rows.
2. **Wiki files are tagged** with `wiki_source = true` (new boolean column on `kms_files` — see §7). This allows any query to exclude wiki synthesis with `WHERE wiki_source = false`.
3. **Wiki articles live in a separate subdirectory** (`wiki/` inside the user's vault root or configured output path). They are never written into the same directory as raw source files.
4. **Deleting a wiki article** only removes the `kms_wiki_articles` row and the `kms_files` entry for the wiki file. Raw source `kms_files` rows and their `kms_chunks` are untouched.
5. **Re-compilation is idempotent**: the wiki compiler uses `UPSERT` on `kms_wiki_articles` keyed by `(user_id, slug)`, and overwrites the `.md` file if the slug already exists.

---

## 3. Transcript → Drive → Backlink Flow

### 3.1 Current Gap

The existing voice pipeline works correctly end-to-end:

```
audio/video file → kms.embed queue
→ embed_handler.py routes to kms.voice queue
→ TranscriptionHandler (voice-app) runs Whisper
→ publishes TranscriptionResultMessage to kms.embed
→ embed_handler.py processes extracted_text, stores chunks in Qdrant
```

Two things are missing:
1. The transcript text is stored in `kms_chunks` but **never written back to Drive or local filesystem** as a standalone `.md` file. The user cannot find it in their Obsidian vault or Drive folder alongside the video.
2. There is no **explicit backlink** in the database between the transcript file and the source video file. The `KmsTranscriptionLink` table exists but links `kms_file_id` to `voice_transcription_id`, not file-to-file.

### 3.2 Enhanced Flow

```
Video/audio file discovered (scan-worker)
  ↓ publishes to kms.embed
embed_handler.py detects AUDIO_VIDEO_MIME_TYPES
  ↓ publishes VoiceJobMessage to kms.voice
TranscriptionHandler (voice-app/app/handlers/transcription_handler.py)
  — runs WhisperService.transcribe()
  — updates kms_voice_jobs to COMPLETED
  ↓ publishes TranscriptionResultMessage to kms.embed

embed_handler.py receives TranscriptionResultMessage (source_type == "voice")
  — chunks and embeds transcript text into Qdrant
  — persists kms_chunks rows
  ↓
  [NEW] calls TranscriptFiler.file_transcript(msg, transcript_text)
    TranscriptFiler (services/embed-worker/app/services/transcript_filer.py):
      1. Constructs filename: f"{stem}-transcript.md"
      2. Formats transcript as Markdown with YAML frontmatter
      3. If source_type == "google_drive":
           GoogleDriveUploader.upload(parent_folder_id, filename, content)
      4. If source_type in ("local", "obsidian"):
           writes file to same directory as source video on local filesystem
      5. Publishes FileDiscoveredMessage to kms.embed for the new transcript file
         (so scan-worker picks it up and indexes it normally)
      6. Calls BacklinkRegistrar.register(
             source_file_id=video_file_id,
             target_file_id=transcript_file_id,
             link_type="transcript",
             user_id=user_id
         )
```

**Transcript Markdown format** (written by `TranscriptFiler`):

```markdown
---
source_file_id: "550e8400-e29b-41d4-a716-446655440000"
source_filename: "weekly-standup-2026-04-01.mp4"
transcribed_at: "2026-04-04T10:30:00Z"
provider: "whisper"
language: "en"
link_type: "transcript"
---

# Transcript: weekly-standup-2026-04-01.mp4

[Full transcript text from Whisper...]
```

### 3.3 New Module: `TranscriptFiler`

**File**: `services/embed-worker/app/services/transcript_filer.py`

```python
class TranscriptFiler:
    """Writes a completed Whisper transcript back to the origin storage location.

    After the embed-worker processes a TranscriptionResultMessage, this service
    writes the transcript as a {video-name}-transcript.md file alongside the
    source video in Google Drive or local filesystem, then registers the
    transcript-to-video backlink in kms_backlinks.

    Args:
        db_pool: asyncpg connection pool for kms_backlinks INSERT.
        drive_uploader: GoogleDriveUploader instance (None if Drive not configured).
        settings: Resolved application settings.
    """

    async def file_transcript(
        self,
        msg: FileDiscoveredMessage,
        transcript_text: str,
        transcript_file_id: str,  # UUID of the newly created kms_files row
    ) -> None:
        """Write transcript file and register backlink.

        Args:
            msg: The original FileDiscoveredMessage for the video file.
            transcript_text: Full Whisper transcript.
            transcript_file_id: UUID of the kms_files row for the new transcript file.

        Raises:
            TranscriptFileError: If write to Drive or local filesystem fails.
            BacklinkRegistrationError: If INSERT to kms_backlinks fails.
        """
```

**New upload helper**: `services/embed-worker/app/connectors/google_drive_uploader.py`

This is the write counterpart to the existing `google_drive_downloader.py`. It uses the same AES-256-GCM token decryption logic to authenticate and calls `files().create()` on the Drive API.

```python
class GoogleDriveUploader:
    """Uploads file content to Google Drive using stored OAuth2 credentials.

    Uses the same AES-256-GCM credential decryption scheme as
    GoogleDriveDownloader. One instance is created per source_id and cached
    on EmbedHandler.

    Args:
        encrypted_tokens: AES-256-GCM token blob (base64) from kms_sources.
        client_id: OAuth2 client ID.
        client_secret: OAuth2 client secret.
    """

    async def upload(
        self,
        parent_folder_id: str,
        filename: str,
        content: str,
        mime_type: str = "text/markdown",
    ) -> str:
        """Upload a file to a Drive folder and return the new file ID.

        Args:
            parent_folder_id: Drive folder ID to upload into.
            filename: Name for the new file.
            content: UTF-8 text content.
            mime_type: MIME type of the uploaded file.

        Returns:
            The Google Drive file ID of the newly created file.

        Raises:
            DriveUploadError: If the Drive API call fails.
        """
```

### 3.4 `kms_backlinks` Table

See §7 for the full DDL. Summary:

- `source_file_id` → the video/audio `kms_files` UUID
- `target_file_id` → the transcript `kms_files` UUID
- `link_type = 'transcript'`
- `UNIQUE(source_file_id, target_file_id, link_type)` prevents duplicate registrations on re-run

**New class**: `services/embed-worker/app/services/backlink_registrar.py`

```python
class BacklinkRegistrar:
    """Inserts rows into kms_backlinks via asyncpg.

    Uses INSERT ... ON CONFLICT DO NOTHING so re-runs are idempotent.

    Args:
        db_pool: asyncpg connection pool.
    """

    async def register(
        self,
        source_file_id: str,
        target_file_id: str,
        link_type: str,
        user_id: str,
        metadata: dict | None = None,
    ) -> None:
        """Register a backlink between two kms_files rows."""
```

---

## 4. Enhanced Search — Multi-Approach Combination

The existing `search-api` (`search-api/src/search/`) has a clean three-service pipeline: `Bm25Service` → `SemanticService` → `RrfService` → `SearchService`. All enhancements slot into this pipeline without replacing any existing code.

### 4.1 BGE-M3 Sparse Vectors (SPLADE-style)

**Current state**: `EmbeddingService` (`services/embed-worker/app/services/embedding_service.py`) calls `BGEM3FlagModel.encode()` and returns only `dense_vecs` (1024-dim float32 array). The `lexical_weights` output (sparse token-weight dict) is discarded.

**Enhancement**: Extract `lexical_weights` from the same `encode()` call (no model reload, no latency increase — it's computed in the same forward pass) and store as a Qdrant named sparse vector.

**Changes to `embedding_service.py`**:

```python
def embed(self, texts: list[str]) -> dict:
    """Encode texts into BGE-M3 dense and sparse vectors.

    Returns:
        Dict with keys:
          - "dense": list of 1024-dim float32 vectors
          - "sparse": list of dicts {token_id: weight} (SPLADE-style)
    """
    output = self._model.encode(
        texts,
        return_dense=True,
        return_sparse=True,   # NEW: previously False
        return_colbert_vecs=False,
    )
    return {
        "dense": output["dense_vecs"].tolist(),
        "sparse": output["lexical_weights"],  # list of {int: float} dicts
    }
```

**Changes to `qdrant_service.py`**:

`ChunkPoint.vector` changes from `list[float]` to a dict with named vectors:

```python
@dataclass
class ChunkPoint:
    id: str
    # Named vector map: "dense" (existing) + "sparse" (new, if enabled)
    vectors: dict  # {"dense": list[float], "sparse": SparseVector | None}
    payload: dict = field(default_factory=dict)
```

Qdrant collection must be configured with named vectors. On first run with `search.sparseVectors.enabled = true`, a migration creates the `sparse` named vector config on the `kms_chunks` collection.

**New file**: `search-api/src/search/sparse.service.ts`

```typescript
/**
 * SparseService queries Qdrant using BGE-M3 sparse (SPLADE-style) vectors.
 *
 * Sparse ANN search is executed against the "sparse" named vector in the
 * kms_chunks collection. It complements SemanticService (dense ANN) by
 * providing exact-term recall similar to learned BM25.
 *
 * Feature-flag guarded: only active when search.sparseVectors.enabled = true.
 */
@Injectable()
export class SparseService {
  /**
   * Encodes the query into a sparse token-weight vector and runs
   * Qdrant sparse ANN search.
   *
   * @param query   - Raw search query string
   * @param userId  - Caller user ID for payload filtering
   * @param limit   - Maximum results to return
   * @param sourceIds - Optional source UUID filter
   * @returns Ranked SearchResult array with sparse similarity scores
   */
  async search(
    query: string,
    userId: string,
    limit: number,
    sourceIds?: string[],
  ): Promise<SearchResult[]>
}
```

### 4.2 Cross-Encoder Reranking

**Current state**: `search.service.ts` returns RRF-fused results with no post-fusion reranking. Tier 3 in the tiered retrieval (EXPLAIN/SYNTHESIZE intents) has a skeleton but no reranker is called.

**Model**: `cross-encoder/ms-marco-MiniLM-L-6-v2` (~90 MB, runs on CPU in ~50 ms for 50 candidates). Deployed as a sidecar FastAPI service: `services/rerank-sidecar/`.

**New file**: `search-api/src/search/rerank.service.ts`

```typescript
/**
 * RerankService calls the rerank-sidecar FastAPI service to re-score
 * query-document pairs using a cross-encoder model.
 *
 * Unlike the bi-encoder (BGE-M3), the cross-encoder reads the query and
 * document together, giving significantly more accurate relevance scores
 * at the cost of O(n) latency (n = candidate count).
 *
 * Only called at Tier 3 (EXPLAIN/SYNTHESIZE intent) — not for LOOKUP queries.
 * Feature-flag guarded: search.crossEncoderRerank.enabled.
 *
 * @param query      - Raw search query
 * @param candidates - Top-K results from RRF fusion (K = topKBeforeRerank config)
 * @returns Re-scored and re-sorted SearchResult array
 */
@Injectable()
export class RerankService {
  async rerank(
    query: string,
    candidates: SearchResult[],
  ): Promise<SearchResult[]>
}
```

**New service**: `services/rerank-sidecar/` (new directory)

```
services/rerank-sidecar/
├── Dockerfile
├── requirements.txt
├── app/
│   ├── main.py          # FastAPI app, POST /rerank
│   └── reranker.py      # CrossEncoder model wrapper
```

```python
# app/reranker.py
class CrossEncoderReranker:
    """Wraps sentence-transformers CrossEncoder for query-document rescoring.

    Args:
        model_name: HuggingFace model ID. Default: cross-encoder/ms-marco-MiniLM-L-6-v2.
    """

    def score(self, query: str, documents: list[str]) -> list[float]:
        """Score query-document pairs.

        Args:
            query: Search query.
            documents: List of document text strings (chunk content).

        Returns:
            List of float scores, same order as documents.
        """
```

### 4.3 Graph-Enhanced Search

**Current state**: `graph-worker` builds Neo4j nodes and relationships (`(:File)-[:MENTIONS]->(:Entity)`, `(:Entity)-[:CO_OCCURS_WITH]->(:Entity)`). The `search-api` does not query Neo4j at all.

**Enhancement**: After initial retrieval, extract entity names from the query using the same `EntityExtractor` logic, find their neighbors in Neo4j, and inject the neighbor file IDs into a second Qdrant lookup.

**New file**: `search-api/src/search/graph-expansion.service.ts`

```typescript
/**
 * GraphExpansionService augments retrieval by finding entity neighbors in Neo4j.
 *
 * Flow:
 * 1. Extract named entities from query using NER (spaCy via HTTP sidecar, or regex fallback).
 * 2. For each entity, run Cypher: MATCH (:Entity {name: $name})<-[:MENTIONS]-(f:File) RETURN f.id
 * 3. Fetch chunks from Qdrant for the returned file IDs.
 * 4. Merge into the existing result set (deduplication by chunk ID).
 *
 * Feature-flag guarded: search.graphExpansion.enabled + features.graph.enabled.
 * Max traversal hops: search.graphExpansion.maxHops (default: 2).
 *
 * @param query          - Original search query
 * @param initialResults - RRF-fused results from Tier 2
 * @param userId         - For Qdrant payload filtering
 * @returns Augmented result set including graph neighbors
 */
@Injectable()
export class GraphExpansionService {
  async expand(
    query: string,
    initialResults: SearchResult[],
    userId: string,
  ): Promise<SearchResult[]>
}
```

### 4.4 MMR (Maximal Marginal Relevance) Diversity Reranking

**Current state**: `RrfService.fuse()` returns results sorted purely by RRF score. Top results often contain 4–5 near-identical chunks from the same document.

**Enhancement**: Apply MMR after RRF fusion. This is a pure TypeScript algorithm — no new dependency, no new service.

**New file**: `search-api/src/search/mmr.service.ts`

```typescript
/**
 * MmrService implements Maximal Marginal Relevance re-ranking.
 *
 * MMR selects results that are both relevant to the query AND diverse relative
 * to already-selected results. Formula (Carbonell & Goldstein, 1998):
 *
 *   argmax_d [ λ * sim(query, d) - (1-λ) * max_{s ∈ selected} sim(d, s) ]
 *
 * Where sim(d, s) is approximated by comparing metadata (fileId, topic tags)
 * and text overlap (Jaccard on top-N tokens). Full vector similarity requires
 * dense vectors from Qdrant, which adds a round-trip — the metadata approximation
 * runs inline in ~1ms and is the default.
 *
 * λ (lambda) defaults to 0.7: 70% relevance weight, 30% diversity penalty.
 * Configurable via search.mmrDiversity.lambda in .kms/config.json.
 *
 * Applied after RRF fusion, always enabled by default (pure code, no deps).
 *
 * @param candidates - RRF-fused result list (descending score)
 * @param limit      - Number of diverse results to return
 * @param lambda     - Balance between relevance and diversity (0–1, default 0.7)
 * @returns Reranked, diverse SearchResult array of length <= limit
 */
@Injectable()
export class MmrService {
  rerank(
    candidates: SearchResult[],
    limit: number,
    lambda?: number,
  ): SearchResult[]
}
```

### 4.5 Query Expansion

**Two expansion strategies** (independent, can run together):

**Strategy A — Graph vocabulary expansion (no LLM required)**:
- Query Neo4j for entity aliases and synonyms: `MATCH (e:Entity {name: $term})-[:ALIAS_OF|SYNONYM_OF]->(alt) RETURN alt.name`
- Append matched aliases to the BM25 query using PostgreSQL `ts_query` OR operator.
- Applied only when `search.graphExpansion.enabled = true`.
- Implementation: new private method `_expandWithGraphVocabulary()` in `Bm25Service`.

**Strategy B — LLM paraphrase expansion (requires `llm.enabled = true`)**:
- Prompt: `"Generate 2 alternative phrasings of this search query that use different vocabulary: {query}"`
- Run original query + both alternatives in parallel against Qdrant dense ANN.
- Merge the three result lists via RRF before passing to Tier 3.
- Applied only at Tier 4 (SYNTHESIZE intent with LLM enabled).
- Implementation: new method `_expandWithLLM()` in `SearchService`.

### 4.6 Parent-Child Chunking

**Current state**: `text_chunker.py` in `services/embed-worker/app/chunkers/text_chunker.py` produces 512-token chunks with 64-token overlap. These are stored in both `kms_chunks` (PostgreSQL) and Qdrant.

**Problem**: A retrieved 512-token chunk often lacks surrounding context — it starts mid-paragraph, cutting off the explanation that precedes it.

**Enhancement**: Store two levels of chunks per document:
- **Child chunks** (128 tokens, 16-token overlap): used for precise ANN retrieval — smaller = more specific match.
- **Parent chunks** (512 tokens, 64-token overlap): used for context return — when a child chunk matches, return its parent chunk's text to the LLM.

Child chunk Qdrant payload gains a new field: `parent_chunk_id: str` pointing to the 512-token parent's Qdrant point ID.

**Changes required**:
- `text_chunker.py`: new `chunk_hierarchical()` function returning `(child_chunks, parent_chunks)` pairs.
- `embed_handler.py`: when `search.parentChildChunking.enabled = true`, upsert both child and parent points; child points carry `parent_chunk_id` in payload.
- `search-api/src/search/semantic.service.ts`: after ANN search on child vectors, resolve `parent_chunk_id` for each result and return parent text instead of child text.

**Note**: This requires re-embedding existing content. Migration path: add a background job (`kms.reembed` queue) triggered manually after enabling the flag. Existing 512-token chunks remain in Qdrant as the "dense only" path until re-embedding completes.

### 4.7 Contextual Compression (Tier 4 only)

After Tier 3 retrieval, the RAG context often contains entire 512-token chunks where only 1–2 sentences actually answer the query. Contextual compression extracts only the most relevant sentences before passing context to the LLM.

**Implementation**: new method `_compressContext()` in `services/rag-service/` (not `search-api`).

Prompt template:
```
Given the search query: "{query}"
Extract only the sentences from the following text that directly address the query.
Return ONLY the extracted sentences, no preamble.

Text:
{chunk_text}
```

Activated only when `llm.enabled = true` and query intent is `SYNTHESIZE`.

### 4.8 Complete Enhanced Search Architecture

```
Query arrives at POST /search (search-api, port 8001)
  │
  ▼
[Tier 0] Redis fingerprint cache (key = SHA256(query + userId + filters))
  │ HIT → return cached response (~1ms)
  │ MISS ↓
  │
  ├─ intent classifier (keyword match: LOOKUP | FIND | EXPLAIN | SYNTHESIZE)
  │
  ▼
[Tier 1] LOOKUP intent → BM25 only (Bm25Service.search())
  │       Result → cache → return (~50ms)
  │
  │ FIND | EXPLAIN | SYNTHESIZE intent ↓
  │
  ▼
[Tier 2] Parallel retrieval:
  ├── BM25 (Bm25Service.search())
  │     └── [if graphExpansion.enabled] expand query with graph vocabulary aliases
  ├── Dense ANN (SemanticService.search() → Qdrant "dense" named vector)
  └── [if sparseVectors.enabled] Sparse ANN (SparseService.search() → Qdrant "sparse" named vector)
  │
  ▼
  RrfService.fuse([bm25Results, denseResults, sparseResults?], limit * 5)
  │
  ▼
  [if mmrDiversity.enabled] MmrService.rerank(fused, limit, lambda=0.7)
  │ Result → cache → return for FIND intent (~80ms)
  │
  │ EXPLAIN | SYNTHESIZE intent ↓
  │
  ▼
[Tier 3] Graph expansion + cross-encoder reranking:
  ├── [if graphExpansion.enabled] GraphExpansionService.expand(query, mmrResults)
  │     → Cypher lookup → additional file IDs → Qdrant point fetch → merge
  └── [if crossEncoderRerank.enabled] RerankService.rerank(query, top-50 candidates)
  │   → HTTP call to rerank-sidecar (POST /rerank) → re-scored list
  │
  ▼
  [if queryExpansion.enabled + llm.enabled] LLM paraphrase expansion (Strategy B)
  │ Result → cache → return for EXPLAIN intent (~200–400ms)
  │
  │ SYNTHESIZE intent + llm.enabled ↓
  │
  ▼
[Tier 4] LLM generation (rag-service):
  ├── [if llm.enabled] contextual compression per chunk
  └── LLM call with compressed context → streamed SSE response
  │
  ▼
  Cache Tier 4 result in Redis → return
```

**Updated `search.service.ts` method signature additions:**

```typescript
// New private methods added to SearchService:
private async runTier2Parallel(query: string, userId: string, limit: number, sourceIds?: string[]): Promise<SearchResult[]>
private async runTier3Enhancement(query: string, tier2Results: SearchResult[], userId: string): Promise<SearchResult[]>
private classifyIntent(query: string): 'LOOKUP' | 'FIND' | 'EXPLAIN' | 'SYNTHESIZE'
```

---

## 5. Content Diversity — Gap Completion

| Content Type | Current Implementation | Gap | Fix | New File |
|---|---|---|---|---|
| Text / Markdown | `text.py`, `markdown.py` — full support | None | — | — |
| PDF | `pdf.py` — `pdfminer.six` text extraction | Table structure lost; cells run together | Add `camelot-py` for table extraction; fall back to pdfminer for non-table pages | `pdf.py` (extend existing) |
| DOCX | `docx.py` — `python-docx` | Adequate for most cases | — | — |
| HTML | `html.py` | Web clips work fine | — | — |
| XLSX / CSV | `xlsx.py` — openpyxl row-join | Rows extracted as `col1\tcol2\tcol3` — no semantic framing; a cell value of "87" is meaningless without header | Add row-as-sentence formatter: `"Row 3: Revenue=87, Region=APAC, Quarter=Q4"` | `xlsx.py` (extend `_row_to_sentence()`) |
| Images | `image.py` — Tesseract OCR | OCR returns empty string for photos/diagrams; no visual description | Add vision model call (LLaVA via Ollama, or `moondream` standalone) when `features.visionDescription.enabled = true`; falls back to OCR if model unavailable | `image.py` (extend with `_describe_with_vision()`) |
| Audio / Video | Whisper via voice-app — full transcription | Transcript not written back to Drive/local; no backlink | TranscriptFiler (see §3) | `transcript_filer.py` (new) |
| Google Workspace Docs | `google_drive_downloader.py` exports as `text/plain` | Heading structure and tables lost in plain-text export | Change export MIME to `text/html` for `vnd.google-apps.document`; pass HTML to `html.py` extractor | `google_drive_downloader.py` (change `_GAPPS_EXPORT_MIME` for `document`) |
| Code files (.py, .ts, .js, .go, etc.) | No extractor registered — files silently skipped | Zero code understanding | Add `CodeExtractor` with symbol extraction (function names, class names, docstrings) | `code.py` (new) |

### New Extractor: `services/embed-worker/app/extractors/code.py`

```python
class CodeExtractor(BaseExtractor):
    """Extract semantic content from source code files.

    Extraction strategy:
    1. Extract file-level docstring / module comment (first block comment).
    2. Extract function and class definitions with their docstrings using
       tree-sitter (for Python/JS/TS) or regex fallback for other languages.
    3. Format as structured text: "Function: {name}. Signature: {sig}. {docstring}"
    4. Include the full source as a trailing section for keyword search.

    Languages supported via tree-sitter: Python, TypeScript, JavaScript, Go, Rust.
    Languages via regex fallback: Java, C, C++, Ruby, shell scripts.

    Args:
        None — language detection is automatic via mime_type and file extension.
    """

    supported_mime_types = [
        "text/x-python",
        "text/typescript",
        "text/javascript",
        "application/x-go",
        "text/x-rust",
        "text/x-java",
        "text/x-c",
        "text/x-sh",
    ]

    async def extract(self, file_path: Path) -> str:
        """Extract semantic content from a source code file.

        Args:
            file_path: Path to the source code file.

        Returns:
            Structured text combining symbol index and full source.

        Raises:
            ExtractionError: If file cannot be read or parsed.
        """
```

**`extractors/registry.py` update**: Add `CodeExtractor` to `EXTRACTOR_REGISTRY` mapping.

### PDF Table Enhancement

Extend `pdf.py`'s `_extract_sync()` to attempt `camelot.read_pdf()` first. If camelot finds tables, format each table as pipe-delimited Markdown. Merge table content with pdfminer's text flow.

```python
def _extract_sync(self, file_path: Path) -> str:
    """Extract text from PDF, preserving table structure where possible.

    Tries camelot-py for table extraction first (requires ghostscript).
    Falls back to pdfminer.six for text-only pages.

    Args:
        file_path: Path to the PDF file.

    Returns:
        Extracted text with tables formatted as Markdown pipe tables.
    """
```

### XLSX Row-as-Sentence Enhancement

Extend `xlsx.py`'s `_extract_sync()` with a `_row_to_sentence()` helper:

```python
def _row_to_sentence(self, headers: list[str], row: list) -> str:
    """Convert a spreadsheet row into a natural-language sentence.

    Args:
        headers: Column header names from row 0.
        row: Cell values for this data row.

    Returns:
        String like "Revenue: 87, Region: APAC, Quarter: Q4"
    """
```

### Vision Model for Images

When `features.visionDescription.enabled = true`, `image.py` attempts an Ollama API call to `moondream` or `llava` before running Tesseract:

```python
async def _describe_with_vision(self, file_path: Path) -> str:
    """Request a visual description from a local vision model via Ollama.

    Args:
        file_path: Path to the image file.

    Returns:
        Natural-language description of image content, or empty string
        if vision model is unavailable or feature is disabled.
    """
```

---

## 6. Wiki Health Check

The `/wiki-health-check` Claude Code skill (`skills/wiki-health-check/SKILL.md`) publishes an AMQP message to `kms.wiki.health` queue. The `wiki-compiler` service also consumes this queue (separate handler from article compilation).

### 6.1 Health Check Analyses

**Orphan Detection**:
- Query: `SELECT id, slug FROM kms_wiki_articles WHERE user_id = $1`
- For each article, check `kms_backlinks WHERE target_file_id = article.file_id` — count zero = orphan.
- Also check whether the article's `source_file_ids` still exist in `kms_files` (not deleted).

**Stale Detection**:
- For each `kms_wiki_articles` row, fetch `MAX(updated_at)` from `kms_files` for all `source_file_ids`.
- If `MAX(updated_at) > kms_wiki_articles.generated_at`, mark `stale = true` in DB and flag in report.

**Gap Detection**:
- Cluster `kms_files` by topic tag (from `kms_chunks` payload field `topic`).
- Any topic with ≥ `features.wiki.autoTriggerThreshold` files but zero `kms_wiki_articles` rows = gap.
- Report lists gap topics sorted by file count descending.

**Consistency Check** (requires `llm.enabled = true`):
- Find pairs of wiki articles on the same topic.
- For each pair, ask LLM: `"Do these two summaries contradict each other? Answer YES/NO and explain."`
- Flag contradictory pairs in the health report.

**Connection Suggestions**:
- For each pair of topics, compute Jaccard similarity of their `source_file_ids` sets.
- Pairs with similarity > 0.3 but no cross-article backlinks = suggest merge or cross-link.

**Missing Data Imputation** (optional, requires `llm.enabled = true`):
- When a gap topic is detected, optionally trigger `/wiki-compile {topic}` to fill it.
- Controlled by `wiki.health.autoFillGaps` flag (default: `false` — user confirms first).

### 6.2 Health Report Format

The health check outputs `wiki/health-reports/health-report-{YYYY-MM-DD}.md`:

```markdown
---
wiki_type: health_report
generated_at: "2026-04-04T10:30:00Z"
summary: "3 orphans, 2 stale, 1 gap, 1 consistency issue found"
---

# Wiki Health Report — 2026-04-04

## Summary
| Check | Count |
|-------|-------|
| Orphan articles | 3 |
| Stale articles | 2 |
| Topic gaps | 1 |
| Consistency issues | 1 |
| Connection suggestions | 2 |

## Orphan Articles (no backlinks, source files may be deleted)
- `rag/rag-pipeline-v1.md` — source files deleted 2026-03-15

## Stale Articles (source files updated after synthesis)
- `embeddings/bge-m3.md` — source updated 2026-04-01, article generated 2026-03-20

## Topic Gaps (files indexed but no wiki article)
- **voice-transcription** — 8 files, 0 articles → run `/wiki-compile voice-transcription`

## Consistency Issues
- `rag/rag-pipeline.md` and `search/hybrid-search.md` may contradict on RRF k-value

## Connection Suggestions
- Topics **rag** and **search** share 6 source files → consider cross-links or merge
```

The report is filed as a new `kms_wiki_articles` row with `wiki_type = 'health_report'` and published to `kms.embed` so it gets indexed and appears in search results.

---

## 7. New Database Schema (Additive Only)

All changes are additive. No existing column is modified or dropped. Every migration is backward-compatible.

### New Table: `kms_backlinks`

```sql
-- Migration: NNNN_add_kms_backlinks.sql
CREATE TABLE kms_backlinks (
  id               UUID         PRIMARY KEY DEFAULT gen_random_uuid(),
  source_file_id   UUID         NOT NULL REFERENCES kms_files(id) ON DELETE CASCADE,
  target_file_id   UUID         NOT NULL REFERENCES kms_files(id) ON DELETE CASCADE,
  user_id          UUID         NOT NULL,
  link_type        VARCHAR(50)  NOT NULL,
  -- link_type values:
  --   'transcript'      : source = video kms_file, target = transcript kms_file
  --   'wiki_synthesis'  : source = wiki article kms_file, target = contributing kms_file
  --   'obsidian_wikilink': Obsidian [[wikilink]] reference extracted by scan-worker
  --   'auto_concept'    : graph-worker detected strong entity co-occurrence
  metadata         JSONB        NOT NULL DEFAULT '{}',
  created_at       TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
  CONSTRAINT kms_backlinks_unique UNIQUE (source_file_id, target_file_id, link_type)
);

CREATE INDEX idx_kms_backlinks_source   ON kms_backlinks(source_file_id);
CREATE INDEX idx_kms_backlinks_target   ON kms_backlinks(target_file_id);
CREATE INDEX idx_kms_backlinks_user     ON kms_backlinks(user_id);
CREATE INDEX idx_kms_backlinks_type     ON kms_backlinks(link_type);
```

**Prisma model** (add to `kms-api/prisma/schema.prisma`):

```prisma
model KmsBacklink {
  id           String   @id @default(uuid()) @db.Uuid
  sourceFileId String   @map("source_file_id") @db.Uuid
  targetFileId String   @map("target_file_id") @db.Uuid
  userId       String   @map("user_id") @db.Uuid
  linkType     String   @map("link_type") @db.VarChar(50)
  metadata     Json     @default("{}")
  createdAt    DateTime @default(now()) @map("created_at") @db.Timestamptz

  sourceFile KmsFile @relation("BacklinkSource", fields: [sourceFileId], references: [id], onDelete: Cascade)
  targetFile KmsFile @relation("BacklinkTarget", fields: [targetFileId], references: [id], onDelete: Cascade)

  @@unique([sourceFileId, targetFileId, linkType])
  @@index([sourceFileId])
  @@index([targetFileId])
  @@index([userId])
  @@map("kms_backlinks")
}
```

### New Table: `kms_wiki_articles`

```sql
-- Migration: NNNN_add_kms_wiki_articles.sql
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
```

**Prisma model**:

```prisma
model KmsWikiArticle {
  id            String    @id @default(uuid()) @db.Uuid
  userId        String    @map("user_id") @db.Uuid
  slug          String    @db.VarChar(255)
  topic         String    @db.VarChar(255)
  wikiType      String    @map("wiki_type") @db.VarChar(50)
  fileId        String?   @map("file_id") @db.Uuid
  sourceFileIds String[]  @map("source_file_ids") @db.Uuid
  summary       String?   @db.Text
  generatedAt   DateTime  @default(now()) @map("generated_at") @db.Timestamptz
  stale         Boolean   @default(false)

  file KmsFile? @relation(fields: [fileId], references: [id], onDelete: SetNull)

  @@unique([userId, slug])
  @@index([userId, topic])
  @@map("kms_wiki_articles")
}
```

### New Column: `kms_files.wiki_source`

```sql
-- Migration: NNNN_add_wiki_source_to_kms_files.sql
ALTER TABLE kms_files
  ADD COLUMN wiki_source BOOLEAN NOT NULL DEFAULT false;

-- Partial index: only wiki files need this index — keeps it small
CREATE INDEX idx_kms_files_wiki_source ON kms_files(user_id) WHERE wiki_source = true;
```

**Prisma schema addition** to `model KmsFile`:

```prisma
wikiSource Boolean @default(false) @map("wiki_source")
```

### Backlink Relations on `KmsFile`

Add to the existing `KmsFile` Prisma model:

```prisma
backlinksAsSource KmsBacklink[] @relation("BacklinkSource")
backlinksAsTarget KmsBacklink[] @relation("BacklinkTarget")
wikiArticle       KmsWikiArticle?
```

---

## 8. New Feature Flags

Additions to `.kms/config.json` under `features:`. All new flags default to `false` (except `mmrDiversity.enabled` which defaults to `true` since it is pure in-process logic with no external dependency).

```json
{
  "features": {
    "wiki": {
      "enabled": false,
      "outputPath": "wiki/",
      "autoTriggerThreshold": 5,
      "comment_autoTriggerThreshold": "Number of new indexed files on a topic before auto-compiling",
      "3layerThreshold": 50,
      "comment_3layerThreshold": "Article count above which L1+L2 CONTEXT.md files are maintained",
      "llmProvider": "inherit",
      "comment_llmProvider": "inherit = use root llm config; or override with specific provider",
      "health": {
        "autoFillGaps": false,
        "comment": "If true, health-check automatically queues compilation for gap topics"
      }
    },
    "transcriptWriteback": {
      "enabled": true,
      "format": "markdown",
      "comment_format": "markdown | plaintext",
      "writebackToDrive": true,
      "writebackToLocal": true,
      "comment": "Writes Whisper transcript as {video-name}-transcript.md alongside source video"
    },
    "visionDescription": {
      "enabled": false,
      "ollamaModel": "moondream",
      "comment": "Adds visual description for images that return empty OCR text. Requires Ollama."
    }
  },
  "search": {
    "sparseVectors": {
      "enabled": false,
      "comment": "Extracts BGE-M3 sparse (SPLADE-style) vectors and stores as Qdrant named vector 'sparse'. Requires re-embedding."
    },
    "crossEncoderRerank": {
      "enabled": false,
      "model": "cross-encoder/ms-marco-MiniLM-L-6-v2",
      "topKBeforeRerank": 50,
      "comment": "Applied at Tier 3 (EXPLAIN/SYNTHESIZE intent only). Requires rerank-sidecar service."
    },
    "graphExpansion": {
      "enabled": false,
      "maxHops": 2,
      "comment": "Expands retrieval with Neo4j entity neighbors. Requires features.graph.enabled = true."
    },
    "mmrDiversity": {
      "enabled": true,
      "lambda": 0.7,
      "comment": "Applied after RRF fusion. Lambda: 1.0 = pure relevance, 0.0 = pure diversity. No external dependency."
    },
    "queryExpansion": {
      "graphVocabulary": {
        "enabled": false,
        "comment": "Expands BM25 query with entity aliases from Neo4j. Requires graphExpansion.enabled."
      },
      "llmParaphrase": {
        "enabled": false,
        "comment": "Generates query variants via LLM for SYNTHESIZE intent. Requires llm.enabled."
      }
    },
    "parentChildChunking": {
      "enabled": false,
      "parentChunkSize": 512,
      "childChunkSize": 128,
      "comment": "Stores small child chunks for precision retrieval, returns parent context. Requires re-embedding existing content."
    },
    "contextualCompression": {
      "enabled": false,
      "comment": "LLM extracts most relevant sentences from each chunk before RAG generation. Tier 4 only. Requires llm.enabled."
    }
  }
}
```

---

## 9. New Services and Skills Required

### 9.1 New Python Service: `services/wiki-compiler/`

```
services/wiki-compiler/
├── Dockerfile
├── pyproject.toml
├── requirements.txt
├── tests/
│   ├── test_wiki_generator.py
│   ├── test_context_maintainer.py
│   └── test_health_checker.py
└── app/
    ├── __init__.py
    ├── config.py
    ├── main.py               # aio-pika consumer startup, lifespan
    ├── telemetry.py          # OTel configure_telemetry()
    ├── worker.py             # connect_robust(), consume kms.wiki.compile + kms.wiki.health
    ├── models/
    │   ├── __init__.py
    │   └── messages.py       # WikiCompileMessage, WikiHealthMessage Pydantic models
    ├── handlers/
    │   ├── __init__.py
    │   ├── compile_handler.py   # Processes WikiCompileMessage
    │   └── health_handler.py    # Processes WikiHealthMessage
    ├── services/
    │   ├── __init__.py
    │   ├── chunk_fetcher.py     # Reads kms_chunks from PostgreSQL via asyncpg
    │   ├── qdrant_reader.py     # Fetches chunk vectors/payloads from Qdrant
    │   ├── wiki_generator.py    # LLM synthesis of wiki articles
    │   ├── context_maintainer.py # Auto-maintains L1+L2 CONTEXT.md files
    │   ├── article_writer.py    # Writes .md files to local/Drive output path
    │   └── health_checker.py    # Orphan/stale/gap/consistency analysis
    └── utils/
        ├── __init__.py
        ├── errors.py            # WikiCompilerError, WikiHealthError subclasses of KMSWorkerError
        └── frontmatter.py       # YAML frontmatter builder
```

**Key class signatures:**

```python
# app/services/wiki_generator.py
class WikiGenerator:
    """Synthesises wiki articles from kms_chunk content using an LLM.

    Reads chunk content from PostgreSQL (chunk_fetcher), calls the configured
    LLM (Ollama or OpenRouter via llm config), and returns structured Markdown.

    Args:
        llm_client: Async HTTP client pointed at LLM provider.
        chunk_fetcher: ChunkFetcher instance for DB reads.
        settings: Resolved application settings.
    """

    async def generate(
        self,
        topic: str,
        wiki_type: str,
        source_file_ids: list[str],
        user_id: str,
    ) -> str:
        """Generate a wiki article for the given topic and source files.

        Args:
            topic: Human-readable topic name.
            wiki_type: One of 'concept', 'summary', 'topic_overview'.
            source_file_ids: List of kms_files UUIDs to synthesise from.
            user_id: Owning user UUID for DB queries.

        Returns:
            Full Markdown article body (without frontmatter — caller adds it).

        Raises:
            WikiGenerationError: If LLM call fails after retries.
        """
```

```python
# app/services/context_maintainer.py
class ContextMaintainer:
    """Rebuilds the L1 and L2 CONTEXT.md files for the wiki hierarchy.

    Called after every article write when wiki article count exceeds
    features.wiki['3layerThreshold'].

    No LLM calls — purely metadata aggregation from kms_wiki_articles.

    Args:
        db_pool: asyncpg connection pool.
        output_path: Root wiki/ directory path.
    """

    async def rebuild_l2(self, topic: str, user_id: str) -> None:
        """Rebuild wiki/{topic}/CONTEXT.md from kms_wiki_articles rows."""

    async def rebuild_l1(self, user_id: str) -> None:
        """Rebuild wiki/CONTEXT.md from all topic L2 CONTEXT files."""
```

**AMQP queues consumed by wiki-compiler**:
- `kms.wiki.compile` — triggers article synthesis
- `kms.wiki.health` — triggers health check analysis

**AMQP queue published to**:
- `kms.embed` — publishes `FileDiscoveredMessage` for each newly created wiki `.md` file so it gets indexed normally.

**`docker-compose.kms.yml` addition**:

```yaml
wiki-compiler:
  build: ./services/wiki-compiler
  environment:
    - RABBITMQ_URL=${RABBITMQ_URL}
    - DATABASE_URL=${DATABASE_URL}
    - QDRANT_URL=${QDRANT_URL}
    - LLM_PROVIDER=${LLM_PROVIDER:-ollama}
    - OLLAMA_BASE_URL=${OLLAMA_BASE_URL:-http://ollama:11434}
    - WIKI_OUTPUT_PATH=/wiki
    - MOCK_LLM=${MOCK_LLM:-true}
  volumes:
    - wiki-output:/wiki
  depends_on:
    - rabbitmq
    - postgres
    - qdrant
  restart: unless-stopped
```

### 9.2 New Python Module: `TranscriptFiler`

**File**: `services/embed-worker/app/services/transcript_filer.py`
**File**: `services/embed-worker/app/services/backlink_registrar.py`
**File**: `services/embed-worker/app/connectors/google_drive_uploader.py`

These three files are added to the existing `embed-worker` service — no new Docker service required. They are called from `embed_handler.py`'s existing `_handle_voice_result()` path (the branch that processes `extracted_text` when `source_type == "voice"`).

The call site in `embed_handler.py` after chunking/embedding completes:

```python
# In EmbedHandler._handle_voice_result() — called when source_type == "voice"
# After all chunks are embedded and kms_chunks rows are inserted:
if settings.features.get("transcriptWriteback", {}).get("enabled", False):
    await self._transcript_filer.file_transcript(
        msg=msg,
        transcript_text=extracted_text,
        transcript_file_id=str(file_row_id),
    )
```

### 9.3 New Sidecar Service: `services/rerank-sidecar/`

```
services/rerank-sidecar/
├── Dockerfile
├── requirements.txt
└── app/
    ├── main.py       # FastAPI, POST /rerank, GET /health
    └── reranker.py   # CrossEncoderReranker class
```

API contract (`POST /rerank`):

```json
// Request
{
  "query": "how does RRF fusion work",
  "documents": ["chunk text 1", "chunk text 2", "..."]
}

// Response
{
  "scores": [0.92, 0.41, "..."]
}
```

`search-api` calls this via `RerankService` using `axios` with a 5-second timeout. If the sidecar is unavailable or times out, `RerankService` logs a warning and returns the original unre-ranked list (graceful degradation).

### 9.4 Search-API Service Additions

New files in `search-api/src/search/`:

| File | Class | Responsibility |
|------|-------|----------------|
| `sparse.service.ts` | `SparseService` | Qdrant sparse named vector ANN search |
| `rerank.service.ts` | `RerankService` | HTTP call to rerank-sidecar |
| `mmr.service.ts` | `MmrService` | In-process MMR diversity reranking |
| `graph-expansion.service.ts` | `GraphExpansionService` | Neo4j Cypher entity-neighbor expansion |

All four are injected into `SearchService` and registered in `search.module.ts`.

### 9.5 New Claude Code Skills

**`/wiki-compile` skill** — `skills/kb-wiki-compiler/SKILL.md`:

Triggered by phrases: "compile the wiki", "build wiki articles", "synthesise wiki for [topic]", "update wiki".

Publishes `WikiCompileMessage` to `kms.wiki.compile` queue:

```json
{
  "user_id": "{{current_user_id}}",
  "topic": "{{optional topic argument}}",
  "force_rebuild": false
}
```

**`/wiki-health-check` skill** — `skills/wiki-health-check/SKILL.md`:

Triggered by phrases: "check wiki health", "find orphan articles", "wiki gaps", "stale wiki".

Publishes `WikiHealthMessage` to `kms.wiki.health` queue:

```json
{
  "user_id": "{{current_user_id}}",
  "checks": ["orphans", "stale", "gaps", "consistency", "connections"]
}
```

**`/kb-smart-search` skill** — `skills/kb-smart-search/SKILL.md`:

Triggered by phrases: "how does search work", "explain the search pipeline", "what search modes are available".

Reads `.kms/config.json` search flags and renders the current search configuration in human-readable form, showing which tiers are active and which are disabled.

---

## 10. Implementation Sequence (Phased)

Each phase is independently shippable. Later phases build on earlier ones but do not require completing the entire roadmap before going live.

### Phase 1 — Foundation (No New Services, ~1 week)

**Goal**: All DB schema changes land and the cheapest search enhancement (MMR) goes live.

| Task | File(s) | Complexity |
|------|---------|------------|
| Write Prisma migration for `kms_backlinks` | `kms-api/prisma/migrations/` | Low |
| Write Prisma migration for `kms_wiki_articles` | `kms-api/prisma/migrations/` | Low |
| Write Prisma migration for `kms_files.wiki_source` | `kms-api/prisma/migrations/` | Low |
| Add `KmsBacklink`, `KmsWikiArticle` Prisma models | `kms-api/prisma/schema.prisma` | Low |
| Add `wiki_source` field to `KmsFile` Prisma model | `kms-api/prisma/schema.prisma` | Low |
| Implement `MmrService` | `search-api/src/search/mmr.service.ts` | Medium |
| Register `MmrService` in `search.module.ts` | `search-api/src/search/search.module.ts` | Low |
| Wire `MmrService.rerank()` into `SearchService` after RRF | `search-api/src/search/search.service.ts` | Low |
| Add `mmrDiversity` feature flag to `.kms/config.json` | `.kms/config.json` | Low |
| Unit tests for `MmrService` (happy path, λ edge cases, empty input) | `search-api/src/search/mmr.service.spec.ts` | Medium |

**Acceptance criteria**:
- All three migrations apply cleanly against the existing schema.
- `MmrService` unit tests pass (≥80% coverage).
- Hybrid search results are visibly more diverse (no 5 consecutive chunks from same file).
- `wiki_source` column present on `kms_files` — verified via `\d kms_files` in psql.

### Phase 2 — Transcript Write-Back (~1 week)

**Goal**: Whisper transcripts appear in Drive/Obsidian as `.md` files with proper backlinks.

| Task | File(s) | Complexity |
|------|---------|------------|
| Implement `BacklinkRegistrar` | `services/embed-worker/app/services/backlink_registrar.py` | Low |
| Implement `GoogleDriveUploader` | `services/embed-worker/app/connectors/google_drive_uploader.py` | Medium |
| Implement `TranscriptFiler` | `services/embed-worker/app/services/transcript_filer.py` | Medium |
| Wire `TranscriptFiler` into `embed_handler.py` voice result path | `services/embed-worker/app/handlers/embed_handler.py` | Low |
| Add `transcriptWriteback` feature flag to `.kms/config.json` | `.kms/config.json` | Low |
| Unit tests for `TranscriptFiler` (Drive write, local write, backlink registration) | `services/embed-worker/tests/test_transcript_filer.py` | Medium |
| Unit tests for `BacklinkRegistrar` (insert, idempotency on conflict) | `services/embed-worker/tests/test_backlink_registrar.py` | Low |

**Acceptance criteria**:
- Transcribe a test MP4 file → `{name}-transcript.md` appears in Drive folder alongside video.
- `kms_backlinks` row exists with `link_type = 'transcript'`.
- Re-running transcription does not create a duplicate backlink row.
- `TranscriptFiler` gracefully skips when `transcriptWriteback.enabled = false`.

### Phase 3 — Search Enhancements (~2 weeks)

**Goal**: BGE-M3 sparse vectors in Qdrant, cross-encoder reranker deployed, graph expansion wired.

| Task | File(s) | Complexity |
|------|---------|------------|
| Extract sparse vectors in `EmbeddingService.embed()` | `services/embed-worker/app/services/embedding_service.py` | Medium |
| Update `ChunkPoint` and `QdrantService.upsert()` for named vectors | `services/embed-worker/app/services/qdrant_service.py` | Medium |
| Create `SparseService` in search-api | `search-api/src/search/sparse.service.ts` | Medium |
| Implement `rerank-sidecar` FastAPI service | `services/rerank-sidecar/` | Medium |
| Implement `RerankService` in search-api | `search-api/src/search/rerank.service.ts` | Low |
| Implement `GraphExpansionService` in search-api | `search-api/src/search/graph-expansion.service.ts` | High |
| Wire all three into `SearchService` Tier 2/3 | `search-api/src/search/search.service.ts` | Medium |
| Add all new feature flags to `.kms/config.json` | `.kms/config.json` | Low |
| Add `rerank-sidecar` to `docker-compose.kms.yml` | `docker-compose.kms.yml` | Low |
| Tests for `SparseService`, `RerankService`, `GraphExpansionService` | `search-api/src/search/*.spec.ts` | High |

**Acceptance criteria**:
- `SparseService` returns results from Qdrant sparse vector search (enabled via flag).
- `RerankService` calls rerank-sidecar and reorders results; degrades gracefully if sidecar down.
- `GraphExpansionService` injects Neo4j neighbor file results into Tier 3 retrieval.
- All flags default to `false`; existing search behaviour unchanged when all flags off.

### Phase 4 — Smart Wiki Compiler (~2 weeks)

**Goal**: First wiki articles synthesised and visible in Obsidian vault.

| Task | File(s) | Complexity |
|------|---------|------------|
| Scaffold `services/wiki-compiler/` directory structure | `services/wiki-compiler/` | Low |
| Implement `ChunkFetcher` (asyncpg queries to kms_chunks) | `services/wiki-compiler/app/services/chunk_fetcher.py` | Medium |
| Implement `WikiGenerator` (LLM synthesis) | `services/wiki-compiler/app/services/wiki_generator.py` | High |
| Implement `ArticleWriter` (write .md + publish to kms.embed) | `services/wiki-compiler/app/services/article_writer.py` | Medium |
| Implement `ContextMaintainer` (L1+L2 CONTEXT.md) | `services/wiki-compiler/app/services/context_maintainer.py` | Medium |
| Implement `CompileHandler` (AMQP consumer) | `services/wiki-compiler/app/handlers/compile_handler.py` | Medium |
| Add `kms.wiki.compile` queue to RabbitMQ topology | `kms-api/src/queue/` | Low |
| Add `wiki-compiler` to `docker-compose.kms.yml` | `docker-compose.kms.yml` | Low |
| Add `wiki` feature flags to `.kms/config.json` | `.kms/config.json` | Low |
| Create `/wiki-compile` Claude Code skill | `skills/kb-wiki-compiler/SKILL.md` | Low |
| Tests for `WikiGenerator`, `ContextMaintainer`, `ArticleWriter` | `services/wiki-compiler/tests/` | High |

**Acceptance criteria**:
- Running `/wiki-compile rag` produces at least one `wiki/rag/*.md` file in the configured output path.
- `kms_wiki_articles` row inserted with correct `slug`, `topic`, `source_file_ids`.
- New wiki `.md` file published to `kms.embed` and indexed in Qdrant.
- `wiki/CONTEXT.md` and `wiki/rag/CONTEXT.md` auto-created when article count exceeds threshold.
- Re-running `/wiki-compile` with same topic is idempotent (no duplicate rows).

### Phase 5 — Wiki Health Check (~1 week)

**Goal**: `/wiki-health-check` skill produces actionable health report.

| Task | File(s) | Complexity |
|------|---------|------------|
| Implement `HealthChecker` (orphan, stale, gap, consistency analyses) | `services/wiki-compiler/app/services/health_checker.py` | High |
| Implement `HealthHandler` (AMQP consumer for `kms.wiki.health`) | `services/wiki-compiler/app/handlers/health_handler.py` | Medium |
| Add `kms.wiki.health` queue to RabbitMQ topology | `kms-api/src/queue/` | Low |
| Create `/wiki-health-check` Claude Code skill | `skills/wiki-health-check/SKILL.md` | Low |
| Tests for `HealthChecker` (each analysis type, edge cases) | `services/wiki-compiler/tests/test_health_checker.py` | High |

**Acceptance criteria**:
- Running `/wiki-health-check` produces `wiki/health-reports/health-report-{date}.md`.
- Report correctly identifies: at least one orphan article (test fixture), one gap topic (test fixture).
- Health report file published to `kms.embed` and searchable.

### Phase 6 — Content Diversity (~1–2 weeks, partially parallelisable)

**Goal**: Code files, improved PDF tables, XLSX row context, and vision descriptions all supported.

| Task | File(s) | Complexity | Dependency |
|------|---------|------------|------------|
| Implement `CodeExtractor` | `services/embed-worker/app/extractors/code.py` | High | None |
| Register `CodeExtractor` in `extractors/registry.py` | `services/embed-worker/app/extractors/registry.py` | Low | CodeExtractor |
| Extend `PdfExtractor` with camelot table extraction | `services/embed-worker/app/extractors/pdf.py` | Medium | None |
| Extend `XlsxExtractor` with row-as-sentence formatter | `services/embed-worker/app/extractors/xlsx.py` | Low | None |
| Extend `ImageExtractor` with vision model description | `services/embed-worker/app/extractors/image.py` | Medium | Ollama vision model |
| Change Google Workspace Docs export to `text/html` | `services/embed-worker/app/connectors/google_drive_downloader.py` | Low | None |
| Add `visionDescription` feature flag to `.kms/config.json` | `.kms/config.json` | Low | None |
| Parent-child chunking in `text_chunker.py` | `services/embed-worker/app/chunkers/text_chunker.py` | High | Phase 3 sparse vectors |
| Tests for `CodeExtractor`, extended `PdfExtractor`, extended `XlsxExtractor` | `services/embed-worker/tests/extractors/` | Medium | Each extractor |

**Acceptance criteria**:
- A `.py` file indexed via scan-worker produces chunks containing function names and docstrings.
- A PDF with a table produces chunks where table data is formatted as Markdown pipe tables.
- An XLSX row chunk reads as `"Revenue: 87, Region: APAC, Quarter: Q4"` not `"87\tAPAC\tQ4"`.
- A photo with no text (when `visionDescription.enabled = true` and Ollama running) produces a description chunk rather than an empty chunk.
- All `CodeExtractor` unit tests cover Python, TypeScript, and regex fallback paths.

---

## Appendix A: Queue Topology Summary

| Queue | Produced by | Consumed by | Message Type |
|-------|-------------|-------------|--------------|
| `kms.scan` | kms-api, scan-worker | scan-worker | `ScanJobMessage` |
| `kms.embed` | scan-worker, voice-app, wiki-compiler, transcript-filer | embed-worker | `FileDiscoveredMessage` |
| `kms.voice` | embed-worker | voice-app | `VoiceJobMessage` |
| `kms.dedup` | embed-worker | dedup-worker | `DedupJobMessage` |
| `kms.graph` | embed-worker | graph-worker | `GraphJobMessage` |
| `kms.wiki.compile` | kms-api (auto-trigger), Claude skill | wiki-compiler | `WikiCompileMessage` |
| `kms.wiki.health` | Claude skill | wiki-compiler | `WikiHealthMessage` |

---

## Appendix B: New Environment Variables

Add to `.env.prod.example` and `.env.dev`:

```bash
# Wiki compiler
WIKI_OUTPUT_PATH=/wiki
MOCK_LLM=true   # false in production with a real LLM provider

# Rerank sidecar
RERANK_SIDECAR_URL=http://rerank-sidecar:8080
RERANK_TIMEOUT_MS=5000

# Vision description (optional)
VISION_MODEL=moondream   # or llava
```

---

## Appendix C: Files Changed Per Phase (Quick Reference)

| Phase | New Files | Modified Files |
|-------|-----------|----------------|
| 1 | `mmr.service.ts`, `mmr.service.spec.ts`, 3 migration SQL files | `schema.prisma`, `search.module.ts`, `search.service.ts`, `config.json` |
| 2 | `transcript_filer.py`, `backlink_registrar.py`, `google_drive_uploader.py`, `test_transcript_filer.py`, `test_backlink_registrar.py` | `embed_handler.py`, `config.json` |
| 3 | `sparse.service.ts`, `rerank.service.ts`, `graph-expansion.service.ts`, `services/rerank-sidecar/` (new dir) | `embedding_service.py`, `qdrant_service.py`, `search.service.ts`, `search.module.ts`, `docker-compose.kms.yml`, `config.json` |
| 4 | `services/wiki-compiler/` (new service dir), `skills/kb-wiki-compiler/SKILL.md` | `docker-compose.kms.yml`, `config.json`, queue topology |
| 5 | `health_checker.py`, `health_handler.py`, `skills/wiki-health-check/SKILL.md` | `wiki-compiler/app/worker.py`, queue topology |
| 6 | `extractors/code.py` | `extractors/pdf.py`, `extractors/xlsx.py`, `extractors/image.py`, `extractors/registry.py`, `connectors/google_drive_downloader.py`, `chunkers/text_chunker.py`, `config.json` |
