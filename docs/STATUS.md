# KMS Project Status — Single Source of Truth

> **This is the living status document. Update it at the END of every session.**
> Read this FIRST at the start of every new session before touching any code.

**Last updated:** 2026-06-01  
**Updated by:** Phase 0 start — TDD baseline tests written  
**Overall health:** 🟡 AMBER — core pipeline works, 3 hard stubs + 6 wiring gaps block production quality  
**Active branch:** `feat/phase-0-tdd-baseline`  
**Current phase:** Phase 0 — TDD Baseline (in progress)

---

## How to Use This Document

At the **start** of every session:
1. Read the **Current Focus** section — that's what we're working on.
2. Check **P0 Blockers** — never work on P1/P2 while a P0 is open.
3. Pick the next unchecked item in the current phase from `docs/TDD-MASTER-PLAN.md`.

At the **end** of every session:
1. Update the `[ ]` checkboxes to `[x]` for anything completed.
2. Update test counts in the **TDD Coverage Tracker**.
3. Add any new findings to the relevant section.
4. Update **Last updated** date above.
5. Note any manual test checkpoints the user needs to run.

---

## Current Focus — Phase 0: TDD Baseline

**Goal:** Write integration + E2E tests for everything claimed to be working. Red = actually broken. Green = confirmed working. No guessing.

**This week's target:**
- [x] kms-api health + auth integration test suite — `test/integration/health/health.e2e.spec.ts`, `test/integration/files/files.e2e.spec.ts`, `test/integration/search/search.e2e.spec.ts` written
- [ ] Run kms-api integration tests with stack up (needs Docker running)
- [x] Dedup pipeline test — `test_p0_dedup_webhook.py` — **3 RED ✅, 4 green** (documents P0-1)
- [x] Graph worker NER test — `test_p0_ner_stub.py` — **5 RED ✅, 3 green** (documents P0-2)
- [x] embed-worker extractor registry test — `test_p1_extractor_registry.py` — **15 RED ✅, 4 green** (documents P1-2)
- [x] embed-worker handler wiring test — `test_p1_handler_wiring.py` — **RED ✅** (documents P1-3/P1-4)
- [x] search-api module wiring test — `search-module-wiring.spec.ts` — written (documents P1-1)
- [ ] Google Drive sync integration test (needs Drive credentials)

---

## P0 Blockers — Must Fix Before Any New Feature

These are **silent failures** — the system appears to work but produces wrong output.

| # | Service | Problem | Evidence | Assigned Phase |
|---|---------|---------|----------|----------------|
| **P0-1** | `dedup-worker` | `_notify_duplicate_stub()` — detects duplicates but never tells kms-api | `services/dedup-worker/app/handlers/dedup_handler.py` — comment: "TODO: replace with real HTTP PATCH" | Phase 1 |
| **P0-2** | `graph-worker` | `_extract_entities_stub()` — NER returns hardcoded "Example Corp" + "Alice Smith" | `services/graph-worker/app/handlers/graph_handler.py` — fake entity extraction | Phase 1 |
| **P0-3** | `frontend` | `SearchResult` type mismatch with search-api response DTOs | Frontend type vs actual API response shape — causes runtime type errors | Phase 1 |

---

## P1 Gaps — Implemented but Not Wired (Dead Code)

Code exists and is tested in unit tests but is **never called at runtime**.

| # | Service | What's not wired | Fix location | Assigned Phase |
|---|---------|-----------------|--------------|----------------|
| **P1-1** | `search-api` | `MMRService, RerankService, SparseService, QueryExpansionService, GraphExpansionService` not in `SearchModule` | `search-api/src/search/search.module.ts` — add to `providers[]` | Phase 2 |
| **P1-2** | `embed-worker` | `CodeExtractor` not registered in extractor registry — `.py`, `.ts`, `.go` files silently dropped | `services/embed-worker/app/extractors/registry.py` — add to `_register_all()` | Phase 2 |
| **P1-3** | `embed-worker` | `BacklinkRegistrar` not imported/called in `embed_handler.py` — no backlinks ever created | `services/embed-worker/app/handlers/embed_handler.py` | Phase 2 |
| **P1-4** | `embed-worker` | `TranscriptFiler` not imported/called in `embed_handler.py` — transcripts never filed | `services/embed-worker/app/handlers/embed_handler.py` | Phase 2 |

---

## P1 Gaps — Feature Flags Off (Pipeline Exists, Disabled in Config)

| # | Feature | Config key | Why it's off | Re-enable in phase |
|---|---------|-----------|-------------|-------------------|
| **P1-5** | RAG chat with LLM | `features.rag.enabled: false` | LLM must be running first | Phase 3 |
| **P1-6** | LLM generation | `llm.enabled: false` | Ollama not confirmed running | Phase 3 |
| **P1-7** | Object Storage (MinIO) | `features.objectStorage.enabled: false` | Using local disk fallback | Phase 4 |
| **P1-8** | ACP sessions | In-memory only | Restart kills sessions | Phase 4 |

---

## P1 Gaps — Infrastructure

| # | Issue | Severity | Fix |
|---|-------|----------|-----|
| **INFRA-1** | `.env.prod` in git with real Google OAuth credentials | 🔴 CRITICAL | Rotate creds + gitignore `.env.prod` immediately |
| **INFRA-2** | No healthchecks on kms-api (dev), rag-service (dev), all workers | 🟠 HIGH | Add healthcheck blocks to docker-compose.kms.yml |
| **INFRA-3** | OTel sampling at 100% | 🟠 HIGH | Set to 0.1 in production |
| **INFRA-4** | `content-worker` not in `docker-compose.prod.yml` | 🟠 HIGH | Add service definition |
| **INFRA-5** | Redis on external `devops-net` — requires separate stack | 🟡 MED | Document prerequisite in kms-start.sh |
| **INFRA-6** | `kms-start.sh` prints wrong URL (8000 vs 8090 port mapping) | 🟢 LOW | Fix output line |

---

## Google Drive Sync — Detailed Status

> Specifically tracked because it's a core user-facing feature and has had issues.

### What was built (as of 2026-04-05 session)
- [x] Google Drive OAuth 2.0 connection flow
- [x] Full scan (first-time sync)
- [x] Delta scan (only changed files since last sync) — `scan-worker/app/connectors/google_drive.py`
- [x] Folder hierarchy columns on `kms_files` (`parent_folder_id`, `is_folder`, `is_gapps_file`) — migration `20260405000001`
- [x] `GET /sources/:id/tree` — Drive folder tree endpoint
- [x] OAuth token auto-refresh cron job — added to kms-api
- [x] `DriveFileTree.tsx` frontend component
- [x] `BulkEmbedButton.tsx` + `EmbedModeIndicator.tsx` frontend

### What is NOT verified (needs integration tests)
- [ ] Token auto-refresh cron: does it actually run before token expiry?
- [ ] Delta sync: does it pick up a file added to Drive after initial sync?
- [ ] Folder selective sync: only syncs user-selected folders?
- [ ] Rate limiting + retry: does it handle Google API 429s?
- [ ] Large Drive accounts: tested with >1000 files?

### Manual Test Checkpoint (user must run)
> After Phase 0 integration tests are green, Gaurav should:
> 1. Connect a Google Drive source in the UI
> 2. Wait for initial scan to complete → verify files appear in `/files`
> 3. Add a new file to Drive → trigger manual sync → verify it appears
> 4. Check token refresh: wait 1hr → trigger sync again → should NOT fail with auth error

---

## Feature Status Matrix

| Module | What it does | Status | Tests | Notes |
|--------|-------------|--------|-------|-------|
| **Auth** (M01) | JWT + API keys + Google OAuth | ✅ Working | 716 total | Full test coverage |
| **Sources** (M02) | File source management | ✅ Working | ✅ | Google Drive, local, Obsidian |
| **File Extraction** (M03) | PDF, DOCX, XLSX, MD, HTML extraction | ✅ Working | ✅ | Code files NOT extracted (P1-2) |
| **Embedding** (M04) | BGE-M3 → Qdrant | ✅ Working | ✅ | Sparse vectors not wired (P1-1) |
| **Search** (M05) | BM25 + semantic + hybrid RRF | ✅ Working | ✅ | MMR/rerank/sparse not wired (P1-1) |
| **Deduplication** (M06) | Detect duplicate files | ⚠️ Stub | 1 test | Detects but never notifies kms-api (P0-1) |
| **Junk detection** (M07) | Flag low-quality files | ✅ Working | ✅ | — |
| **Transcription** (M08) | Whisper voice-to-text | ✅ Working | ✅ | TranscriptFiler not wired (P1-4) |
| **Knowledge Graph** (M09) | Neo4j entity graph | ⚠️ Fake | 4 tests | Hardcoded fake entities (P0-2) |
| **RAG Chat** (M10) | LLM-backed Q&A | ⚠️ Disabled | 7 tests | Feature flag off; LLM disabled |
| **Web UI** (M11) | Next.js frontend | ✅ Mostly | ✅ | 16/26 pages functional; 3 stubs |
| **Obsidian Plugin** (M12) | Obsidian vault integration | ✅ Done | — | 100% complete |
| **ACP Protocol** (M13) | Agent communication | 🟡 Designed | — | Sessions in-memory only |
| **Workflow Engine** (M14) | Multi-step workflows | 🟡 Designed | — | Not implemented yet |
| **External Agents** (M15) | Claude API / MCP integration | 🟡 Designed | — | Stubs only |
| **File Rendering** (M16) | Inline file preview | 📄 Draft | — | Not started |
| **Wiki Compiler** (M17) | LLM wiki synthesis | 🟡 Built | 10 tests | Not wired into Docker compose properly |
| **Wiki 3-layer** (M18) | CONTEXT.md navigation | 🟡 Designed | — | Depends on M17 |
| **Wiki Outputs** (M19) | Marp slides, reports | 📄 Draft | — | Not started |
| **Wiki Health** (M20) | Audit/gap detection | 🟡 Built | 10 tests | Skill exists, service exists |
| **Wiki Search CLI** (M21) | `wiki-search` CLI | 🟡 Built | — | Script exists, not tested e2e |

---

## TDD Coverage Tracker

> Updated each session. Format: `written / passing / target`

| Service | Unit Tests | Integration Tests | E2E Tests | Notes |
|---------|-----------|------------------|-----------|-------|
| **kms-api** | 716/716 ✅ | 3 e2e files written (needs stack) | 0 🔴 | health, files, search e2e written |
| **search-api** | ~40/40 ✅ | 0/? 🔴 | 0/? 🔴 | New services have unit tests but not wired |
| **scan-worker** | 105/105 ✅ | 0/? 🔴 | 0/? 🔴 | Drive integration not confirmed |
| **embed-worker** | ~60/60 ✅ + 26 new (18 red/8 green) | 0/? 🔴 | 0/? 🔴 | P1-2/P1-3/P1-4 documented RED |
| **dedup-worker** | 5/5 ✅ + 7 new (3 red✅/4 green) | 0/? 🔴 | 0/? 🔴 | P0-1 stub documented, RED |
| **graph-worker** | ~20/20 ✅ + 8 new (5 red✅/3 green) | 0/? 🔴 | 0/? 🔴 | P0-2 stub documented, RED |
| **voice-app** | ~25/25 ✅ | 0/? 🔴 | 0/? 🔴 | — |
| **rag-service** | ~35/35 ✅ | 0/? 🔴 | 0/? 🔴 | RAG disabled — tests will reflect this |
| **wiki-compiler** | ~50/50 ✅ | 0/? 🔴 | 0/? 🔴 | — |
| **frontend** | ? | 0/? 🔴 | 0/? 🔴 | Type mismatch with SearchResult (P0-3) |

---

## Manual Test Checkpoints

> These require Gaurav to interact with the UI or terminal. Flagged when ready.

| # | Feature | What to test | Status |
|---|---------|-------------|--------|
| MT-1 | Google Drive sync | Connect Drive → files appear → add file → resync → appears | ⏳ Pending Phase 0 |
| MT-2 | File upload + search | Upload a PDF → wait for embed → search for content → result appears | ⏳ Pending Phase 0 |
| MT-3 | Chat (RAG) | Ask a question about uploaded content → LLM answers with citation | ⏳ Pending Phase 3 |
| MT-4 | Transcription | Upload audio/video → transcript appears as linked file | ⏳ Pending Phase 2 |
| MT-5 | Knowledge graph | Upload files → check graph page → real entities shown | ⏳ Pending Phase 1 |
| MT-6 | Dedup | Upload same file twice → duplicate flagged in UI | ⏳ Pending Phase 1 |

---

## Completed Work Log

| Date | What was done | By |
|------|--------------|-----|
| 2026-06-01 | Full codebase audit — 12 commits, all work preserved | Review session |
| 2026-04-05 | OAuth token refresh cron, Drive folder tree endpoint, folder hierarchy migration, DriveFileTree.tsx | Session |
| 2026-04-04 | Wiki backlinks schema + migration, wiki-compiler service, search-api new services | Session |
| ~2026-03-17 | kms-api 716/716 tests passing | Session |
| ~2026-03-15 | M17 content creator feature (ContentModule, 125 tests) | Session |
| ~2026-03-12 | content-worker Python service (108 tests) | Session |

---

## Decisions Made This Session

| Decision | Rationale |
|----------|-----------|
| Adopt TDD-first approach for all remaining work | Tests are the proof that features work; we have a pattern of building without verifying end-to-end |
| STATUS.md as single source of truth | Too many stale status docs (SPRINT-BOARD.md, old PROJECT-STATUS, MASTER-ROADMAP) causing confusion |
| Fix P0 stubs before building new features | Building on a broken foundation wastes effort |
| Phase 0 = write tests for existing code | Need a red/green baseline before touching anything |
