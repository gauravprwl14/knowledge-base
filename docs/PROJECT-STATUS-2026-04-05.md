# KMS Project Status — Deep Analysis
**Date:** 2026-04-05  
**Branch:** dev  
**Analyst:** Claude Code (automated multi-agent audit)

---

## 1. EXECUTIVE SUMMARY

The Knowledge Management System is a **monorepo of 11 services** (2 NestJS + 7 Python + 1 Next.js frontend + 1 MCP server) with a full observability stack. The core ingestion pipeline (scan → embed → dedup → graph) is implemented and mostly functional. A significant M17 Content Creator feature was added recently. Several critical stubs and gaps exist that block full end-to-end functionality.

**Overall health: AMBER** — Core features work, but 3 hard stubs and several integration gaps prevent a production-ready claim.

---

## 2. SYSTEM ARCHITECTURE AT A GLANCE

```
Browser ──► Next.js (web-ui:3001)
                │
                ▼
         nginx (prod: 80/443)
                │
       ┌────────┴──────────┐
       ▼                   ▼
  kms-api:8000        search-api:8001
  (NestJS core)       (NestJS hybrid search)
       │                   │
       ├─ auth/users        ├─ BM25 (PostgreSQL FTS)
       ├─ sources/files     ├─ Semantic (Qdrant ANN)
       ├─ collections/tags  └─ RRF fusion
       ├─ graph (Neo4j)
       ├─ content (M17)
       ├─ acp / agents      ──► rag-service:8002 (Python LangGraph)
       └─ workflow          ──► url-agent:8004

AMQP pipelines (RabbitMQ):
kms-api ──[kms.scan]──► scan-worker:8010 ──[kms.embed]──► embed-worker:8004
                     └──[kms.dedup]──► dedup-worker:8005
embed-worker ──[kms.voice]──► voice-app:8003 ──[kms.embed]──► embed-worker
embed-worker ──[kms.graph]──► graph-worker:8006 ──► Neo4j
content-worker (no port) ◄──[kms.content]── kms-api
wiki-compiler:8007 ◄──[kms.wiki.compile / kms.wiki.health]── triggers

Databases: PostgreSQL 17 · Redis 7 · Qdrant · Neo4j 5 · MinIO
Observability (dev): OTel Collector → Tempo + Loki + Mimir → Grafana:3000
```

---

## 2.5 DEEP AUDIT: Drive Sync, Embedding, Graph, Wiki

*From /office-hours session 2026-04-05. Full design doc: `~/.gstack/projects/gauravprwl14-knowledge-base/ubuntu-dev-design-20260405-drive-sync-embed-wiki.md`*

### Google Drive Sync — Actual Behavior

| Behavior | Reality |
|----------|---------|
| **Scan batch size** | 50 files/DB-upsert, 100 files/Drive-API-page |
| **Full scan** | Lists all non-GApps files, captures `startPageToken` to Redis for next incremental |
| **Incremental scan** | Drive Changes API (`changes.list`) — detects new/modified/deleted since last token |
| **Deleted file handling** | YES — tombstone message → `handle_file_deleted()` soft-deletes kms_files row |
| **Progress tracking** | Redis `kms:scan:progress:{sourceId}` — updated every 100 files |
| **Token refresh at scan time** | YES — `_ensure_valid_credentials()` in connector |
| **Background token refresh (kms-api)** | **NO** — tokens expire after 1h, no scheduled job |
| **Google Docs/Sheets/Slides** | **SKIPPED** — GApps MIME prefix excluded, no export flow |
| **Rate limit (429)** | `nack(requeue=True)` — DLX handles backoff |
| **Auth failure (401/403)** | One refresh attempt, then `reject` (terminal) |
| **Parent/folder hierarchy** | `parents[]` in source_metadata JSON only — NOT a DB column |
| **webViewLink (Drive URL)** | Stored in `kms_files.web_view_link` ✅ |

### Embedding Pipeline — Actual Behavior

| Behavior | Reality |
|----------|---------|
| **Queue** | `kms.embed`, prefetch=2 (CPU-bound) |
| **Per-message** | One file per AMQP message (not batch) |
| **Text extraction for Drive files** | Downloads to temp file, extracts, deletes — temp download IS happening |
| **Re-embedding on file change** | YES — `external_modified_at` change triggers new embed job |
| **Idempotency** | Deterministic UUID (checksum+chunk_index) → ON CONFLICT DO UPDATE |
| **Chunk size** | 512 chars / 64 char overlap |
| **Vector dims** | 1024 (BGE-M3) |
| **Audio/video files** | Routed to `kms.voice` queue, zero-vector metadata point upserted immediately |
| **Image OCR** | pytesseract extractor exists; **Tesseract binary not verified in Docker image** |
| **Supported formats** | PDF, DOCX, XLSX/CSV, TXT/MD, HTML, code files, images (OCR), audio/video (Whisper) |

### Graph — What's Real vs Fake

| Component | Status |
|-----------|--------|
| File nodes (Neo4j) | ✅ REAL — MERGE on file_id |
| `[[wikilink]]` REFERENCES edges | ✅ REAL — parsed from Markdown files |
| Named entity nodes (PERSON, ORG, GPE) | ❌ **FAKE** — `_extract_entities_stub()` always returns "Example Corp" + "Alice Smith" |
| CO_OCCURS_WITH edges | ❌ **FAKE** — between fake entities |
| MENTIONS edges | ❌ **Fake entities** — edges exist but point to hardcoded values |
| `GraphJobHandler` (newer path, real spaCy) | EXISTS but unclear if triggered from embed pipeline |

**Queue to trigger graph:** `kms.graph` — needs `GraphJobMessage` or `GraphBuildMessage`. Not confirmed that embed-worker publishes to `kms.graph` after embedding.

### Wiki Compiler

| Aspect | Status |
|--------|--------|
| Service code | ✅ Fully implemented (11 test files) |
| Deployment | ❌ Not in default compose profile |
| How to start | `docker compose -f docker-compose.kms.yml --profile wiki up -d wiki-compiler` |
| How to trigger | Publish `WikiCompileMessage` to `kms.wiki.compile` |
| How to trigger health check | Publish `WikiHealthMessage` to `kms.wiki.health` |
| LLM dependency | Uses Anthropic/Ollama for synthesis; falls back to templates if LLM_ENABLED=false |
| Current wiki articles | 0 — never been triggered |

### Drive Files as Reference Links (Not Downloads)

Current behavior — **not what you want**:
- **Scan phase:** Only metadata + `webViewLink` stored. No download. ✅
- **Embed phase:** Files ARE downloaded to temp → extract text → delete temp. Text extraction requires this.
- **Frontend:** `SearchResultCard.tsx` shows "View on Drive" link when `webViewLink` present ✅
- **Missing:** Image thumbnails (Drive has `thumbnailLink` API — not fetched), "Content not available" fallback UI state

Queue Observability:
- **RabbitMQ Management UI:** `http://localhost:15672` (guest/guest) — shows queue depths, DLQ messages, consumer counts ✅
- **Grafana:** `http://localhost:3000` — OTel traces per message
- **Redis scan progress:** `kms:scan:progress:{sourceId}` — polled by frontend

---

## 3. SERVICE-BY-SERVICE STATUS

### 3.1 kms-api (NestJS 11, port 8000)

**Status: COMPLETE — 15 modules, ~85 REST endpoints + 8 SSE streams**

| Module | Purpose | Status | Notes |
|--------|---------|--------|-------|
| auth | JWT + API Key + Google OAuth | ✅ Complete | JTI blocklist in Redis, refresh token rotation |
| users | Profile read | ✅ Complete | GET /users/me |
| health | Liveness/readiness | ✅ Complete | Kubernetes-compatible |
| sources | Google Drive / Local / Obsidian | ✅ Complete | OAuth token encrypted AES-256-GCM |
| files | File CRUD, scan, ingest | ✅ Complete | `updateTags` is a deprecated stub (throws NOT_IMPLEMENTED) |
| search | Hybrid search proxy | ✅ Complete | Proxies to search-api:8001 |
| collections | Named file groups | ✅ Complete | Many-to-many with files |
| tags | Manual + AI-suggested tags | ✅ Complete | Bulk operations supported |
| graph | Neo4j read-only queries | ✅ Complete | Returns empty gracefully if no graph data |
| workflow | URL ingestion fire-and-forget | ✅ Complete | In-process (no BullMQ) |
| content | M17 Content Creator | ✅ Complete | SSE streams, optimistic locking on pieces |
| agents | ACP proxy to rag-service | ✅ Complete | SSE streaming |
| acp | ACP server (sessions) | ✅ Complete | In-memory sessions, TTL-based |
| feature-flags | Feature discovery | ✅ Complete | Public endpoint, no auth required |
| admin | System-wide admin stats | ✅ Complete | ADMIN role only |

**DB models:** 27 (auth, sources, files, chunks, collections, tags, graph, voice, content, workflow)

**Critical gaps in kms-api:**
- `files.service.ts`: `updateTags()` is a stub (always throws GEN0002) — bulk tag update via files endpoint is non-functional
- `ContentJobPublisher` has no reconnect logic on null channel (unlike ScanJobPublisher/EmbedJobPublisher which do) — asymmetric failure behavior
- Google Drive OAuth tokens are NOT auto-refreshed; expired tokens silently fail scans
- ACP sessions are in-memory only — server restart kills all active agent sessions
- No pagination on admin endpoints (risk of timeout on large datasets)

---

### 3.2 search-api (NestJS 11, port 8001)

**Status: COMPLETE AND PRODUCTION-READY**

- BM25 (PostgreSQL FTS) + Semantic (Qdrant 1024-dim BGE-M3) + RRF fusion — all implemented
- Mock modes (`MOCK_BM25=true`, `MOCK_SEMANTIC=true`) for dev without deps
- OpenTelemetry, Pino structured logging, Swagger docs
- 80% coverage threshold enforced in Jest config
- Clean DTOs, proper tenant isolation via `x-user-id` header

**Minor gap:** `x-user-id` header injected by kms-api; direct calls from browser would fail (by design — all search routes through kms-api gateway)

---

### 3.3 scan-worker (Python, port 8010)

**Status: COMPLETE**

- Consumes `kms.scan`, publishes to `kms.embed` + `kms.dedup`
- Pluggable connector architecture (Google Drive, local, Obsidian, external drives)
- Delta/incremental sync, Redis progress tracking
- 12 test files

---

### 3.4 embed-worker (Python, port 8004)

**Status: COMPLETE**

- Full pipeline: text extraction → chunking (512/64 chars) → BGE-M3 embedding → Qdrant upsert + PostgreSQL
- Audio/video files → published to `kms.voice` queue instead
- Exposes HTTP `/embed` for query vectorization (used by search-api + rag-service)
- 16 test files, mock mode available

---

### 3.5 dedup-worker (Python, port 8005)

**Status: PARTIAL — HAS A HARD STUB**

- SHA-256 hash cache in Redis (7-day TTL) ✅
- PostgreSQL `kms_file_duplicates` write ✅
- **STUB:** Does NOT notify kms-api when a duplicate is found. The webhook call to `PATCH /files/:id/duplicate` is stubbed with a TODO comment
- **Impact:** UI cannot display duplicate status; `KmsDuplicateGroup` and `KmsFileDuplicate` DB models are never populated from the worker
- 2 test files (minimal)

---

### 3.6 graph-worker (Python, port 8006)

**Status: PARTIAL — HAS A HARD STUB**

- Neo4j writes for File nodes, wikilink REFERENCES relationships ✅
- **STUB:** `_extract_entities_stub()` returns hardcoded fake entities instead of running spaCy NER
- **Impact:** All named entity graph data is fake (PERSON, ORG, GPE nodes are fabricated test data, not extracted from real content)
- The `kms-api` graph module returns these fake entities to the frontend
- spaCy model download is required but not included in Docker image
- 5 test files

---

### 3.7 voice-app (Python, port 8003)

**Status: COMPLETE**

- Consumes `kms.voice`, runs Whisper transcription, publishes back to `kms.embed`
- Dual consumer: AMQP (primary) + DB poll (fallback)
- REST API for job status queries
- Supports language hints (BCP-47), 500MB file size limit
- 6 test files

---

### 3.8 rag-service (Python, port 8002)

**Status: FUNCTIONAL — ONE PLANNED TODO**

- LangGraph state machine for RAG Q&A pipeline ✅
- Hybrid search (calls search-api) + Qdrant direct + Neo4j graph expansion ✅
- LLM providers: Ollama (local), OpenRouter, Anthropic ✅
- SSE streaming responses ✅
- **TODO M10:** Query rewriting before semantic search is not implemented (planned for Phase 2)
- **TODO:** GraphStateV2 migration pending (legacy state schema in use, functional but harder to debug)
- Graceful degradation when `LLM_ENABLED=false` (returns search excerpts)
- 9 test files

---

### 3.9 wiki-compiler (Python, port 8007)

**Status: COMPLETE — NOT YET DEPLOYED**

- Consumes `kms.wiki.compile` + `kms.wiki.health`
- LLM-based article synthesis + template fallback
- Dual queue pattern (compile vs health)
- DLX retry with 60s TTL
- 11 test files
- **Deployment gap:** No wiki articles have been compiled yet (wiki/ directory empty or minimal). Service needs to be started with `docker compose --profile wiki up -d wiki-compiler` and triggered

---

### 3.10 content-worker (Python, no HTTP port)

**Status: FUNCTIONAL — TWO OPEN TODOs**

- YouTube, Hashnode, generic URL ingestion ✅
- Firecrawl integration for web scraping ✅
- SSRF guard via dnspython ✅
- **TODO-009:** Distributed locking not implemented; concurrency is forced to 1, making content ingestion sequential
- **TODO-014:** Stale job detection not implemented; abandoned jobs persist forever in DB
- 8 test files
- **Deployment gap:** Only in dev compose, NOT in docker-compose.prod.yml

---

### 3.11 Frontend (Next.js 16, port 3001/3003)

**Status: MOSTLY COMPLETE — 2 STUB PAGES**

| Page | Status | Notes |
|------|--------|-------|
| /login, /register | ✅ Complete | JWT + refresh token, OAuth |
| /search | ✅ Complete | Hybrid search with filters |
| /files | ✅ Complete | Browser, upload, delete |
| /dashboard | ✅ Complete | Overview |
| /chat | ✅ Complete | RAG chat interface |
| /graph | ✅ Complete | Knowledge graph visualization |
| /transcribe | ✅ Complete | Voice transcription |
| /drive | ✅ Complete | Google Drive integration |
| /sources | ✅ Complete | Source management |
| /tags | ✅ Complete | Tag management |
| /junk | ✅ Complete | Junk file management |
| /duplicates | ✅ Complete | Duplicate detection UI |
| /collections | ⚠️ Partial | CRUD works, empty/error states incomplete |
| /admin | ⚠️ Partial | Basic only (14 lines) |
| /settings/api-keys | ✅ Complete | API key management |
| /bookmarks | ❌ Stub | "Coming soon" |
| /prompts | ❌ Stub | "Coming soon" |

**Critical gap:** Frontend `SearchResult` type expects `fileName`, `snippet`, `highlights`, `sourceId`, `mimeType`, `createdAt` — but search-api returns `filename`, `content`, no `highlights` or `createdAt`. **Type mismatch may cause runtime errors in search result rendering.**

**Other gaps:**
- Global error boundary has TODO for Sentry/APM integration
- No request tracing (missing `x-request-id` correlation to backend)
- Collections page needs proper loading/error/empty states

---

### 3.12 MCP Server (TypeScript)

**Status: PARTIAL — 2 OF 3 TOOLS ARE STUBS**

| Tool | Status |
|------|--------|
| kms_search | ✅ Complete |
| kms_store | ❌ Stub — registered but not implemented |
| kms_graph_query | ❌ Stub — registered but not implemented |

Claude Code can search the knowledge base via MCP, but cannot store content or query the graph.

---

## 4. WHAT IS WORKING END-TO-END

| Flow | Works? | Notes |
|------|--------|-------|
| User registration + login (JWT) | ✅ | |
| Google OAuth login | ✅ | Fixed in commit ef72021 |
| API key creation + auth | ✅ | |
| Connect Google Drive source | ✅ | OAuth encrypted |
| Trigger scan job | ✅ | Publishes to kms.scan |
| File discovery (scan-worker) | ✅ | All connectors |
| Text extraction + embedding | ✅ | PDF, DOCX, TXT, MD |
| Qdrant vector storage | ✅ | BGE-M3 1024-dim |
| PostgreSQL FTS index | ✅ | BM25 ready |
| Keyword search | ✅ | |
| Semantic search | ✅ | |
| Hybrid search (RRF) | ✅ | |
| Audio/video transcription (Whisper) | ✅ | via voice-app |
| RAG chat (when LLM enabled) | ✅ | Ollama/Anthropic |
| Knowledge graph visualization | ⚠️ | Graph built with FAKE entities (stub) |
| Duplicate detection UI | ⚠️ | Worker detects but never notifies kms-api (stub) |
| Collections CRUD | ✅ | UI incomplete |
| Tags (manual) | ✅ | |
| Content creator jobs (M17) | ✅ | Sequential only (no distributed lock) |
| Wiki compilation | ⚠️ | Service complete, not deployed/triggered |
| MCP kms_search | ✅ | |
| MCP kms_store / kms_graph_query | ❌ | Stubs |

---

## 5. CRITICAL GAPS (PRIORITIZED)

### P0 — Breaks Existing Features

| Gap | Location | Impact |
|-----|----------|--------|
| **dedup-worker webhook stub** | `services/dedup-worker/app/handlers/dedup_handler.py:104-108` | Duplicate files are detected but never marked in DB; UI duplicates page shows nothing |
| **graph-worker NER stub** | `services/graph-worker/app/handlers/graph_handler.py:89-100` | All graph entity data is fabricated; knowledge graph is not real |
| **Frontend SearchResult type mismatch** | `frontend/lib/api/index.ts` vs `search-api` response DTOs | Search results may render broken or missing fields |

### P1 — Limits Key Capabilities

| Gap | Location | Impact |
|-----|----------|--------|
| **Google Drive OAuth token not auto-refreshed** | `kms-api/src/modules/sources/sources.service.ts` | Drive sources expire silently after 1h; scans fail |
| **ContentJobPublisher missing reconnect** | `kms-api/src/modules/content/content-job.publisher.ts` | Content jobs fail immediately on RabbitMQ blip (unlike scan/embed which retry) |
| **content-worker not in prod compose** | `docker-compose.prod.yml` | M17 content creator feature cannot run in production |
| **MCP kms_store / kms_graph_query stubs** | `mcp-server/src/tools/` | Claude Code cannot store or graph-query via MCP |
| **ACP sessions not persisted** | `kms-api/src/modules/acp/acp-session.store.ts` | Server restart kills all active agent sessions |

### P2 — Quality / Completeness

| Gap | Location | Impact |
|-----|----------|--------|
| **files.service.ts updateTags stub** | `kms-api/src/modules/files/files.service.ts:425` | Bulk tag update via files endpoint non-functional |
| **rag-service query rewriting missing** | `services/rag-service/app/graph/nodes.py` | RAG search quality lower for complex queries |
| **content-worker distributed locking** | `services/content-worker/app/config.py:32` | Sequential content jobs only (concurrency=1) |
| **content-worker stale job detection** | `services/content-worker/app/pipeline/runner.py` | Abandoned jobs persist in DB forever |
| **Frontend /bookmarks + /prompts stubs** | `frontend/app/[locale]/(dashboard)/` | Dead navigation links |
| **Collections UI missing states** | `frontend/components/features/` | Poor UX for collections |
| **No error APM (Sentry)** | Frontend global error handler | Production errors not captured |

### P3 — Infrastructure / Observability

| Gap | Location | Impact |
|-----|----------|--------|
| **14 services missing healthchecks** | `docker-compose.kms.yml` | Docker cannot detect container failures |
| **No resource limits on 25 services** | `docker-compose*.yml` | OOM risk in production |
| **No Redis password in dev** | `.env.kms.example` | Dev ≠ prod parity |
| **HSTS commented out in nginx** | `infra/nginx/kms.conf` | Browser cache vulnerability |
| **No backup automation** | `scripts/` | Manual-only volume backups |
| **Feature flags load at startup only** | `kms-api/src/modules/feature-flags/` | Cannot hot-reload feature flags |
| **20 spec files pending** | Sprint 5 backlog | 80% coverage gate unmet |

---

## 6. FEATURE REGISTRY vs REALITY

| Feature | Registry Status | Actual Status |
|---------|----------------|---------------|
| project-setup (M00) | PRD_GATE | ✅ Infrastructure running |
| authentication (M01) | PRD_GATE | ✅ Fully implemented |
| source-integration (M02) | PRD_GATE | ✅ Implemented (Google Drive, Local, Obsidian) |
| content-extraction (M03) | PRD_GATE | ✅ Implemented (PDF, DOCX, TXT, MD) |
| embedding-pipeline (M04) | PRD_GATE | ✅ Implemented (BGE-M3) |
| search (M05) | IMPL | ✅ Complete (BM25 + Semantic + RRF) |
| deduplication (M06) | PRD_GATE | ⚠️ Worker detects, webhook stub |
| junk-detection (M07) | PRD_GATE | ✅ FLAGGED/CONFIRMED/DISMISSED on KmsFile |
| transcription (M08) | IMPL | ✅ Complete (Whisper via voice-app) |
| knowledge-graph (M09) | IMPL | ⚠️ Graph built with fake NER entities |
| rag-chat (M10) | DESIGN | ✅ LangGraph pipeline functional, no query rewrite |
| web-ui (M11) | IMPL | ✅ Most pages complete, 2 stubs |
| obsidian-plugin (M12) | DONE | ✅ Ingest endpoint exists |
| acp-integration (M13) | DESIGN | ✅ ACP server implemented |
| agentic-workflows (M14) | DESIGN | ✅ Agents module + workflow module |
| external-agent-integration (M15) | DESIGN | ✅ Adapters for Codex, Gemini, HTTP, stdio |
| wiki-compiler (M17) | BACKLOG | ✅ Service built, not deployed |
| content-creator (M17 extended) | BACKLOG | ✅ Full M17 feature shipped in kms-api + content-worker |

**Key finding:** The FEATURE_REGISTRY is severely out of date. Most features marked `PRD_GATE` are actually implemented. The registry needs a full resync.

---

## 7. UNCOMMITTED CHANGES SUMMARY

The `dev` branch has ~100+ modified files not yet committed, spanning:
- All 15 kms-api modules (refactored/updated)
- CLAUDE.md (project instructions updated)
- docker-compose.kms.yml (Firecrawl + content-worker additions)
- All packages (shared TS libs)
- Frontend components

The last 5 commits show this is post-merge cleanup state after a multi-branch sprint merge. The uncommitted changes appear to be a large refactor pass (consistent with "fix(kms-api/tests): fix Jest worker explosion + 78 failing test DI mocks" commit).

---

## 7.5 SESSION WORK — 2026-04-05 (COMPLETED THIS SESSION)

### Implemented

| Change | Files | Tests |
|--------|-------|-------|
| **DB migration**: `kms_files.parent_folder_id`, `is_folder`, `is_gapps_file` | `prisma/schema.prisma`, `migrations/20260405000001_*` | — (DDL) |
| **Feature flag**: `features.embedding.mode: "auto"\|"manual"` | `.kms/config.json` | — |
| **scan-worker**: Sync Google Docs/Sheets/Slides as `is_gapps_file=true` (metadata only, status=UNSUPPORTED) | `connectors/google_drive.py`, `models/messages.py` | 5 new tests |
| **scan-worker**: Sync Drive folder entries as `is_folder=true` (status=INDEXED, never embedded) | `connectors/google_drive.py`, `handlers/scan_handler.py` | 3 new tests |
| **scan-worker**: Store `parent_folder_id` from Drive `parents[0]` | `services/file_sync_service.py`, `handlers/scan_handler.py` | — |
| **scan-worker**: Manual embed mode — skip `kms.embed` publish when `mode="manual"` | `handlers/scan_handler.py` | 4 new tests |
| **kms-api**: OAuth token auto-refresh cron (`@Cron '0 */45 * * * *'`) | `sources.service.ts`, `sources.module.ts` | 11 new tests |
| **kms-api**: `GET /sources/:id/tree` — Drive folder tree endpoint | `sources.service.ts`, `sources.controller.ts` | 11 new tests |
| **kms-api**: `GET /files/stats` — embedding analytics | `files.service.ts`, `files.controller.ts` | 3 new tests |
| **kms-api**: DTOs updated (`parentFolderId`, `isFolder`, `isGAppsFile`) | `file-response.dto.ts`, `list-files-response.dto.ts` | — |
| **kms-api**: `bulk-re-embed` extended with `folderExternalId` for folder cascade | `bulk-re-embed.dto.ts`, `files.service.ts`, `files.controller.ts` | 6 new tests |
| **frontend**: `DriveFileTree` component (tree + multi-select + folder cascade) | `components/features/drive/DriveFileTree.tsx` | — |
| **frontend**: `EmbedModeIndicator` component (auto/manual banner) | `components/features/files/EmbedModeIndicator.tsx` | — |
| **frontend**: `BulkEmbedButton` component | `components/features/files/BulkEmbedButton.tsx` | — |
| **frontend**: Sources + Files pages updated with tree + stats + embed controls | `app/[locale]/(dashboard)/sources/page.tsx`, `FilesBrowserPage.tsx`, `FileCard.tsx` | — |

### Test totals after session
- **kms-api**: 716/716 ✅
- **scan-worker**: 105/105 ✅

### What's still not done (next priorities)
- Google Docs/Sheets content export (Drive export API → text/CSV) — Phase 2
- Tesseract binary verification in embed-worker Docker image
- Recursive folder expansion for `bulk-re-embed` (Phase 1 = direct children only)
- End-to-end test with a real Google Drive source connected

---

## 8. RECOMMENDED ACTIONS (NEXT 2 WEEKS)

### Week 1 — Fix Hard Stubs (P0/P1)

1. **Fix dedup-worker webhook** — Implement HTTP PATCH to kms-api to mark files as duplicates when hash match found
2. **Fix graph-worker NER** — Add spaCy model (`en_core_web_sm`) to Docker image, replace stub with real extraction
3. **Fix SearchResult type mismatch** — Align `frontend/lib/api/index.ts` types with search-api response DTOs
4. **Fix ContentJobPublisher reconnect** — Add same lazy-reconnect logic as ScanJobPublisher/EmbedJobPublisher
5. **Add content-worker to docker-compose.prod.yml** — M17 feature cannot reach production without this
6. **Implement Google Drive token refresh** — Add scheduled job or middleware to refresh expiring OAuth tokens

### Week 2 — Quality and Coverage

7. **Write 20 pending spec files** — Unblock Sprint 5 DoD Gate 3 (80% coverage)
8. **Implement MCP kms_store + kms_graph_query** — Complete the MCP server tool set
9. **Update FEATURE_REGISTRY.md** — Run `make registry-sync` and manually update status fields to reflect actual implementation
10. **Fix frontend collections UI** — Add proper loading/empty/error states
11. **Remove or implement /bookmarks and /prompts** — Eliminate stub pages from navigation
12. **Add resource limits to all prod services** — Prevent OOM in production

---

## 9. DOCUMENTATION STATUS

| Doc Type | Count | Health |
|----------|-------|--------|
| PRDs (M00–M21 + standalones) | 34 | ✅ Comprehensive |
| ADRs | 43 | ✅ Exhaustive |
| Sequence Diagrams | 34 | ✅ All flows covered |
| FOR-*.md Feature Guides | Present in docs/development/ | ✅ |
| CONTEXT.md routing files | All levels | ✅ |
| FEATURE_REGISTRY.md | 48 features | ⚠️ Severely out of date — statuses wrong |
| SPRINT-BOARD.md | Sprint 4-5 | ⚠️ Sprint 4 partially complete |
| TODOS.md | 16 items | ✅ 3 implemented, 13 open/deferred |

---

## 10. APPENDIX — KEY FILE PATHS

| Component | Key Files |
|-----------|-----------|
| kms-api entry | `kms-api/src/main.ts`, `kms-api/src/app.module.ts` |
| kms-api modules | `kms-api/src/modules/*/` |
| Prisma schema | `kms-api/prisma/schema.prisma` |
| search-api entry | `search-api/src/main.ts` |
| scan-worker | `services/scan-worker/app/handlers/scan_handler.py` |
| embed-worker | `services/embed-worker/app/handlers/embed_handler.py` |
| dedup-worker stub | `services/dedup-worker/app/handlers/dedup_handler.py:104-108` |
| graph-worker stub | `services/graph-worker/app/handlers/graph_handler.py:89-100` |
| rag-service | `services/rag-service/app/graph/nodes.py` |
| voice-app | `services/voice-app/app/handlers/voice_handler.py` |
| wiki-compiler | `services/wiki-compiler/app/handlers/compile_handler.py` |
| content-worker | `services/content-worker/app/pipeline/runner.py` |
| frontend API client | `frontend/lib/api/client.ts`, `frontend/lib/api/index.ts` |
| MCP server | `mcp-server/src/tools/` |
| Docker dev | `docker-compose.kms.yml` |
| Docker prod | `docker-compose.prod.yml` |
| Nginx config | `infra/nginx/kms.conf` |
| Feature flags | `.kms/config.json` |

---

*This document was auto-generated by a multi-agent codebase audit on 2026-04-05. It reflects the state of the `dev` branch with ~100+ uncommitted modifications. Update after addressing P0/P1 gaps.*
