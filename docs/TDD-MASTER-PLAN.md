# TDD Master Plan — Knowledge Base System

> **Rule:** Write the test first. Red → Green → Refactor. No implementation without a failing test.
> **Track progress in:** `docs/STATUS.md` — update after every session.
> **Read before coding:** Relevant PRD + sequence diagram + this plan section.

**Created:** 2026-06-01  
**Horizon:** 8 weeks  
**Approach:** Phase-gated — no phase starts until the prior phase's tests are green.

---

## How to Use This Plan

Each task has:
1. **Tests to write first** (specific file paths and what to assert)
2. **Implementation** (minimal code to make tests pass)
3. **Verification** (command to run, expected output)
4. **Done criteria** (the tests are green + STATUS.md updated)
5. **Manual checkpoint** flag (if Gaurav needs to test something in the UI)

Phases are ordered by risk — highest-impact fixes first.

---

## Phase 0 — TDD Baseline (Week 1)

**Goal:** Get a red/green map of the entire system. Write integration tests for all "working" features.  
**Why first:** We need to know what actually works before changing anything.  
**Output:** Every service has at least one integration test. Red = known broken. Green = confirmed working.

### Task 0.1 — kms-api Integration Test Suite

**Tests to write:** `kms-api/test/integration/`

```
health.e2e.spec.ts
  ✓ GET /health/live returns 200
  ✓ GET /health/ready returns 200 when DB + RabbitMQ connected

auth.e2e.spec.ts (extend existing)
  ✓ POST /auth/register creates user
  ✓ POST /auth/login returns JWT
  ✓ GET /auth/me returns user with valid JWT
  ✓ GET /auth/me returns 401 with invalid JWT

files.e2e.spec.ts
  ✓ POST /files/upload accepts a PDF (multipart)
  ✓ GET /files returns the uploaded file with status=pending
  ✓ (after embed) GET /files/:id shows status=indexed
  ✓ DELETE /files/:id soft-deletes the file

search.e2e.spec.ts
  ✓ GET /search?q=test returns results after a file is indexed
  ✓ mode=keyword returns BM25 results
  ✓ mode=semantic returns vector results
  ✓ mode=hybrid returns merged results
```

**Run:** `cd kms-api && npm run test:e2e`  
**Done when:** All above pass.

---

### Task 0.2 — scan-worker + embed-worker Pipeline Integration Test

**Tests to write:** `services/scan-worker/tests/test_pipeline_e2e.py`

```python
# Requires: postgres + rabbitmq + qdrant running
test_local_file_scan_to_embed_pipeline:
  - Create a temp .txt file
  - Publish a ScanJobMessage to kms.scan
  - Wait up to 30s for file to appear in kms_files (asyncpg query)
  - Assert file.status == 'indexed'
  - Assert Qdrant has chunk points for the file
  - Assert kms_chunks rows exist in postgres

test_pdf_file_extracted_and_indexed:
  - Create a temp PDF with known text "KMS TEST CONTENT"
  - Publish ScanJobMessage
  - Wait for status=indexed
  - Query search-api: GET /search?q=KMS+TEST+CONTENT
  - Assert result contains the file

test_code_file_silently_dropped:  ← Will FAIL until P1-2 is fixed
  - Create a temp .py file
  - Publish ScanJobMessage
  - Wait 15s
  - Assert file.status == 'failed' or 'no_extractor'  ← currently silently dropped
```

**Run:** `cd services/scan-worker && pytest tests/test_pipeline_e2e.py -v`  
**Expected result:** First two pass, code file test confirms the bug.

---

### Task 0.3 — Google Drive Sync Integration Test

**Tests to write:** `services/scan-worker/tests/test_google_drive_e2e.py`

```python
# Uses real Drive credentials from env (GOOGLE_ACCESS_TOKEN, GOOGLE_REFRESH_TOKEN)
# Skip if creds not available: @pytest.mark.skipif(not os.getenv('GOOGLE_ACCESS_TOKEN'))

test_oauth_token_refresh:
  - Create an expired token (exp = now - 10s)
  - Call refresh_token()
  - Assert new token returned with exp > now + 3500s
  - Assert token stored to DB

test_drive_list_files_returns_results:
  - Call connector.list_files(source_id, folder_id=None)
  - Assert returns list of DriveFile objects
  - Assert each has: id, name, mimeType, modifiedTime

test_delta_sync_detects_new_file:
  - Record current sync_token for a source
  - Upload a test file to Drive (requires write permission)
  - Call delta_scan(source_id)
  - Assert the new file appears in result.new_files
  - Cleanup: delete test file from Drive

test_delta_sync_skips_unchanged_files:
  - Run delta_scan twice with no Drive changes between them
  - Assert second run returns empty new_files
  - Assert sync_token advanced

test_selective_folder_sync_respects_boundary:
  - Configure source with specific folder_id
  - Run scan
  - Assert only files under that folder are returned
  - Assert files outside folder are NOT in result
```

**Run:** `cd services/scan-worker && pytest tests/test_google_drive_e2e.py -v`  
**Manual checkpoint (MT-1):** After these pass, ask Gaurav to connect Drive in UI and manually verify.

---

### Task 0.4 — Dedup Pipeline Test (Expected: Red)

**Tests to write:** `services/dedup-worker/tests/test_dedup_e2e.py`

```python
test_duplicate_detection_notifies_kms_api:
  - Upload same file twice (same SHA-256)
  - Publish DedupCheckMessage to kms.dedup for second file
  - Wait 10s
  - Query kms-api: GET /files/:id → assert status == 'duplicate'
  ← THIS WILL FAIL (P0-1 stub) — that's the point, documents the broken state
  
test_dedup_worker_calls_kms_api_patch:
  - Mock kms-api PATCH /files/:id endpoint
  - Process a DedupCheckMessage with a known duplicate
  - Assert mock received PATCH call with { status: 'duplicate' }
  ← THIS WILL FAIL — documents the stub
```

**Expected result:** Red. These tests define what P0-1 fix must achieve.

---

### Task 0.5 — Graph Worker NER Test (Expected: Red)

**Tests to write:** `services/graph-worker/tests/test_ner_e2e.py`

```python
test_extract_entities_from_real_text:
  - Input: "Barack Obama visited Google headquarters in Mountain View"
  - Call extract_entities(text)
  - Assert entities contain: Barack Obama (PERSON), Google (ORG), Mountain View (GPE)
  ← WILL FAIL — stub returns hardcoded "Example Corp" + "Alice Smith"

test_neo4j_has_real_entities_after_processing:
  - Process a chunk with text "Apple CEO Tim Cook announced"
  - Query Neo4j: MATCH (e:Entity) WHERE e.name = 'Tim Cook' RETURN e
  - Assert entity exists with type=PERSON
  ← WILL FAIL — fake entities go to Neo4j instead
```

**Expected result:** Red. Defines what P0-2 fix must achieve.

---

### Task 0.6 — Frontend SearchResult Type Test

**Tests to write:** `frontend/lib/api/__tests__/search-type.test.ts`

```typescript
test('search API response matches SearchResult type', async () => {
  // Hit real search-api (or MSW mock that mirrors real shape)
  const response = await searchApi.search({ q: 'test', mode: 'hybrid' });
  const result = response.results[0];
  
  // Assert all expected fields exist with correct types
  expect(result).toHaveProperty('id');
  expect(result).toHaveProperty('title');
  expect(result).toHaveProperty('score');
  expect(result).toHaveProperty('highlights');
  expect(typeof result.score).toBe('number');
  // etc — whatever SearchResult type declares
});
```

**Run:** `cd frontend && npx jest lib/api/__tests__/search-type.test.ts`

---

### Phase 0 Done Criteria

- [ ] Task 0.1: kms-api integration tests — all green
- [ ] Task 0.2: Pipeline integration test — .txt and .pdf green, code file confirms bug
- [ ] Task 0.3: Google Drive tests — token refresh + delta sync green (or skip if no creds)
- [ ] Task 0.4: Dedup tests written and red (documents P0-1)
- [ ] Task 0.5: NER tests written and red (documents P0-2)
- [ ] Task 0.6: SearchResult type test written
- [ ] STATUS.md TDD Coverage Tracker updated
- [ ] **Manual checkpoint MT-1:** Gaurav confirms Google Drive connects and syncs in UI

---

## Phase 1 — Fix P0 Hard Stubs (Week 1–2)

**Goal:** Make Phase 0's red tests go green. No fake data in production.

### Task 1.1 — Fix dedup-worker webhook (P0-1)

**Test to turn green:** `test_duplicate_detection_notifies_kms_api` from Task 0.4

**Step 1 — kms-api:** Add `PATCH /files/:id/duplicate` endpoint (or reuse existing file status update)
```
Test file: kms-api/src/modules/files/__tests__/files.duplicate-status.spec.ts
  ✓ PATCH /files/:id/status with { status: 'duplicate', duplicateOfId: uuid } updates DB
  ✓ Returns 200 with updated file
  ✓ Returns 404 if file not found
  ✓ Returns 400 if status not in valid set
```

**Step 2 — dedup-worker:** Replace `_notify_duplicate_stub()` with real HTTP call
```
Test: services/dedup-worker/tests/test_kms_notifier.py
  ✓ notify_duplicate() makes PATCH request to kms-api
  ✓ Retries on 5xx response (max 3 attempts)
  ✓ Logs error and continues on persistent failure (non-retryable)
  ✓ Uses service account API key (not user JWT)
```

**Run:** Phase 0 Task 0.4 tests → now green  
**ADR required:** No — this is completing an existing design decision.

---

### Task 1.2 — Fix graph-worker NER (P0-2)

**Test to turn green:** `test_extract_entities_from_real_text` from Task 0.5

**Step 1:** Wire real spaCy NER into `graph_handler.py`
```
Test: services/graph-worker/tests/test_entity_extractor.py
  ✓ extract_entities("Barack Obama visited Google") returns PERSON + ORG entities
  ✓ extract_entities("") returns empty list (no crash)
  ✓ extract_entities(very_long_text) truncates at 100k chars (no OOM)
  ✓ Supported entity types: PERSON, ORG, GPE, EVENT, PRODUCT (from M09 PRD)
  ✓ Unknown/unwanted entity types are filtered out
```

**Step 2:** Ensure spaCy model is loaded in Dockerfile
```
Test: services/graph-worker/tests/test_spacy_model.py
  ✓ import spacy; nlp = spacy.load('en_core_web_sm') succeeds
  ✓ Model version is en_core_web_sm >= 3.7
```

**Note:** Add `python -m spacy download en_core_web_sm` to graph-worker Dockerfile if missing.  
**ADR required:** No — spaCy was already chosen in M09 PRD.

---

### Task 1.3 — Fix frontend SearchResult type mismatch (P0-3)

**Test to turn green:** `search-type.test.ts` from Task 0.6

**Step 1:** Get actual search-api response shape
```bash
curl -s http://localhost:8001/search?q=test | jq '.results[0]' > /tmp/search-result-sample.json
```

**Step 2:** Audit frontend type vs actual response
```
Test: frontend/lib/api/__tests__/search-type.test.ts
  ✓ Every field in SearchResult type exists in API response
  ✓ No fields in API response are missing from SearchResult type
  ✓ score is number, not string
  ✓ highlights is string[], not string
```

**Step 3:** Fix the type definition or the API response (whichever is wrong)

---

### Phase 1 Done Criteria

- [ ] Task 1.1: dedup webhook implemented — Phase 0 dedup tests now green
- [ ] Task 1.2: real spaCy NER in graph-worker — Phase 0 NER tests now green
- [ ] Task 1.3: SearchResult type aligned — Phase 0 type test now green
- [ ] No hardcoded fake data anywhere in any worker
- [ ] STATUS.md P0 Blockers all marked resolved
- [ ] **Manual checkpoint MT-5:** Gaurav checks graph page — real entities shown
- [ ] **Manual checkpoint MT-6:** Gaurav uploads same file twice — duplicate flagged

---

## Phase 2 — Wire Up Dead Code (Week 2–3)

**Goal:** Every piece of code that was implemented gets plugged into the pipeline.

### Task 2.1 — Wire search-api new services (P1-1)

**Tests to write first:** `search-api/src/search/search.integration.spec.ts`

```typescript
describe('SearchService with all pipeline stages', () => {
  // Requires: real Qdrant + Postgres

  test('MMR reranks results for diversity', async () => {
    // Index 10 highly similar documents
    // Search with mode=hybrid, mmr=true
    // Assert result set is more diverse than raw cosine order
  });

  test('sparse vector search returns results when sparse index exists', async () => {
    // Requires: Qdrant collection has 'sparse' named vector
    // Search with sparse=true
    // Assert results include sparse-matched terms
  });

  test('query expansion broadens result set', async () => {
    // Index doc with "automobile"
    // Search for "car" with expansion=true
    // Assert "automobile" doc appears in results
  });

  test('graph expansion adds related file results', async () => {
    // Files A and B share an entity "Apple Inc" in Neo4j
    // Search returns file A
    // With graph_expansion=true: file B also appears
  });
});
```

**Then implement:** Add to `search.module.ts` providers array:
```typescript
providers: [
  SearchService, Bm25Service, SemanticService, RrfService,
  // ADD:
  MmrService, RerankService, SparseService,
  QueryExpansionService, GraphExpansionService,
]
```

Wire into `SearchService.search()` pipeline.

---

### Task 2.2 — Register CodeExtractor (P1-2)

**Test to turn green:** Pipeline test from Task 0.2 code file test

```python
# services/embed-worker/tests/test_registry_completeness.py
def test_all_code_mime_types_have_extractor():
    code_mimes = [
        'text/x-python', 'application/typescript', 'text/javascript',
        'text/x-go', 'text/x-java-source', 'text/x-rust',
        'text/x-sql', 'text/x-c', 'text/x-c++'
    ]
    for mime in code_mimes:
        extractor = get_extractor(mime)
        assert extractor is not None, f"No extractor for {mime}"
        assert isinstance(extractor, CodeExtractor)

def test_code_extractor_produces_non_empty_text():
    extractor = CodeExtractor()
    text = extractor.extract(Path('/tmp/test.py'), 'text/x-python')
    assert len(text) > 0

def test_code_file_pipeline_end_to_end():
    # Publish embed message for a .py file
    # Assert chunks created in kms_chunks
    # Assert vectors in Qdrant
```

**Then implement:** Add `CodeExtractor` to `_register_all()` in `registry.py`.

---

### Task 2.3 — Wire BacklinkRegistrar (P1-3)

```python
# services/embed-worker/tests/test_backlink_pipeline.py
def test_backlink_created_after_embed():
  # Process a wiki article file (mimeType: text/markdown, has [[wikilinks]])
  # After embed, query kms_backlinks table
  # Assert backlink row exists: source=wiki_article_id, target=linked_page_slug
  
def test_backlink_idempotent():
  # Process same file twice
  # Assert only one backlink row (ON CONFLICT DO NOTHING)
```

**Then implement:** Import and call `BacklinkRegistrar` in `embed_handler.py` after successful embed.

---

### Task 2.4 — Wire TranscriptFiler (P1-4)

```python
# services/embed-worker/tests/test_transcript_pipeline.py
def test_transcript_md_written_after_voice_embed():
  # Process an audio file embed message that has transcript_segments attached
  # Assert: companion .md file written to origin storage path
  # Assert: companion .md file is re-published to kms.embed for indexing

def test_transcript_filer_drive_upload():
  # Audio file from Google Drive source
  # Assert: transcript uploaded back to Drive (mock GoogleDriveUploader)
  # Assert: Drive file ID stored in kms_backlinks

def test_transcript_filer_graceful_fail():
  # GoogleDriveUploader raises exception
  # Assert: error logged, main embed NOT blocked, continues
```

---

### Phase 2 Done Criteria

- [ ] Task 2.1: search-api pipeline tests green (MMR/sparse/query-expansion/graph wired)
- [ ] Task 2.2: code files are embedded — registry test green, pipeline e2e green
- [ ] Task 2.3: backlinks written after wiki article embed
- [ ] Task 2.4: transcripts filed after voice processing
- [ ] **Manual checkpoint MT-4:** Gaurav uploads audio → sees transcript appear as a linked file
- [ ] Run full pipeline: upload PDF → upload .py file → both appear indexed with chunks

---

## Phase 3 — Enable RAG (Week 3–4)

**Goal:** LLM-backed chat works end-to-end. User can ask questions about their knowledge base.

### Task 3.1 — Confirm Ollama is running and reachable

```bash
# tests/infra/test_ollama.sh
curl -s http://localhost:11434/api/tags | jq '.models[].name'
# Must show at least one model (e.g. llama3)
```

**Test:** `services/rag-service/tests/test_llm_connection.py`
```python
def test_ollama_reachable():
    client = httpx.Client(base_url=os.getenv('OLLAMA_BASE_URL'))
    response = client.get('/api/tags')
    assert response.status_code == 200
    assert len(response.json()['models']) > 0

def test_ollama_generates_response():
    # Simple generation, no retrieval
    response = llm_client.generate("Say hello in one word")
    assert len(response) > 0
```

### Task 3.2 — RAG pipeline integration test

**Tests to write:** `services/rag-service/tests/test_rag_e2e.py`

```python
def test_rag_answers_from_indexed_content():
  # Prerequisite: file indexed in Qdrant with text "The capital of France is Paris"
  # POST /api/v1/chat { message: "What is the capital of France?" }
  # Assert: response contains "Paris"
  # Assert: response includes source citation

def test_rag_sse_streams_tokens():
  # POST /api/v1/chat with stream=true
  # Assert: response is text/event-stream
  # Assert: data: tokens arrive before final data: [DONE]

def test_rag_returns_empty_when_no_relevant_docs():
  # POST /api/v1/chat { message: "xyzzy123 nonexistent topic" }
  # Assert: response gracefully says "I don't have information about this"
  # Assert: does NOT hallucinate

def test_tiered_retrieval_tier_0_cache_hit():
  # Ask same question twice
  # Assert: second response time < 100ms (cache hit)
  # Assert: no LLM call on second request (check structlog output)
```

### Task 3.3 — Enable RAG in config

After tests are written (and failing because RAG is off):
1. Set `features.rag.enabled: true` in `.kms/config.json`
2. Set `llm.enabled: true`
3. Run tests → expect green

**Manual checkpoint MT-3:** Ask Gaurav to open chat page, ask a question about an uploaded document.

---

### Phase 3 Done Criteria

- [ ] Task 3.1: Ollama connectivity confirmed
- [ ] Task 3.2: RAG e2e tests all green
- [ ] Task 3.3: Config updated, RAG enabled
- [ ] Query expansion implemented in rag-service (`nodes.py` TODO)
- [ ] **Manual checkpoint MT-3:** Gaurav confirms chat responds with citations

---

## Phase 4 — Production Hardening (Week 4)

**Goal:** The system can run reliably without intervention. No secret leaks. All services self-report health.

### Task 4.1 — Security: Rotate credentials and fix .env.prod

**Actions (no tests needed, but verify):**
1. Rotate `GOOGLE_CLIENT_ID` + `GOOGLE_CLIENT_SECRET` in Google Cloud Console
2. Update `.env.prod` with new values
3. Add `.env.prod` to `.gitignore` (`echo ".env.prod" >> .gitignore`)
4. Create `.env.prod.example` with placeholder values for all keys

**Verify:** `git status` shows `.env.prod` as untracked (ignored).

### Task 4.2 — Add healthchecks to all services

**Tests to write:** `tests/infra/test_healthchecks.sh`

```bash
# All services must respond to health endpoint within 30s of start
services=(
  "kms-api:8090:/api/v1/health/live"
  "search-api:8001:/health"
  "rag-service:8091:/health"
  "scan-worker:8010:/health"
  "embed-worker:8011:/health"
  "voice-app:8003:/health"
  "dedup-worker:8012:/health"
  "graph-worker:8013:/health"
)

for svc in "${services[@]}"; do
  IFS=':' read name port path <<< "$svc"
  HTTP_CODE=$(curl -s -o /dev/null -w "%{http_code}" http://localhost:$port$path)
  echo "$name: $HTTP_CODE"
  [ "$HTTP_CODE" == "200" ] || exit 1
done
```

Then add `healthcheck:` blocks to `docker-compose.kms.yml` for each worker.

### Task 4.3 — Add content-worker to docker-compose.prod.yml

```
Test: tests/infra/test_content_worker_prod.sh
  - docker compose -f docker-compose.prod.yml config → assert content-worker service exists
  - content-worker has healthcheck defined
  - content-worker depends_on: rabbitmq (healthy)
```

### Task 4.4 — Fix OTel sampling rate

```yaml
# infra/otel/config.yaml
processors:
  probabilistic_sampler:
    sampling_percentage: 10  # was 100
```

---

### Phase 4 Done Criteria

- [ ] Task 4.1: `.env.prod` is gitignored, credentials rotated
- [ ] Task 4.2: All 8 services have healthchecks in docker-compose.kms.yml
- [ ] Task 4.3: content-worker in docker-compose.prod.yml
- [ ] Task 4.4: OTel sampling at 10%
- [ ] Fix `kms-start.sh` port 8090 vs 8000 output
- [ ] Full stack `./scripts/kms-start.sh` → all services healthy within 90s

---

## Phase 5 — M13: ACP Protocol Completion (Week 5)

**Goal:** Agent sessions survive kms-api restarts. ACP tool calls are fully implemented.

### Prerequisite Reading
- `docs/prd/PRD-M13-acp.md`
- `docs/architecture/decisions/0012-acp-protocol.md`
- `docs/architecture/sequence-diagrams/09-acp-gateway-session.md`

### Open Decisions to Resolve First (blocking)

| Decision | Options | Who decides |
|----------|---------|------------|
| Permission grant transport | SSE bidirectional vs HTTP endpoint | Gaurav + Claude |
| RAG-service ACP client | In-process function call vs HTTP gateway | Gaurav + Claude |
| Session concurrency | Single vs multiple prompts per session | Gaurav |
| kms_embed synchrony | AMQP RPC reply-queue vs new HTTP endpoint | Gaurav + Claude |

**Process:** For each decision, write a one-page ADR in `docs/architecture/decisions/`, get Gaurav approval, then implement.

### Task 5.1 — Persist ACP sessions to Redis

```typescript
// kms-api/src/modules/acp/acp-session.store.spec.ts (extend existing)
test('session survives service restart', async () => {
  const sessionId = await store.create({ agentId: 'test', userId: 'user1' });
  // Simulate restart by creating new store instance pointing to same Redis
  const store2 = new AcpSessionStore(redisClient);
  const session = await store2.get(sessionId);
  expect(session).not.toBeNull();
  expect(session.agentId).toBe('test');
});

test('session expires after TTL', async () => {
  const sessionId = await store.create({ agentId: 'test', userId: 'user1', ttl: 1 });
  await sleep(1500);
  const session = await store.get(sessionId);
  expect(session).toBeNull();
});
```

### Task 5.2 — Implement kms_store and kms_graph_query MCP tools

```typescript
// kms-api/src/modules/acp/tools/kms-store.spec.ts
test('kms_store saves fact to knowledge base', async () => {
  const result = await tool.execute({ content: 'Claude Code is a CLI tool by Anthropic', type: 'fact' });
  expect(result.success).toBe(true);
  // Verify: chunk appears in Qdrant
  const search = await searchApi.search({ q: 'Claude Code CLI' });
  expect(search.results.length).toBeGreaterThan(0);
});

// kms-api/src/modules/acp/tools/kms-graph-query.spec.ts
test('kms_graph_query traverses Neo4j', async () => {
  // Pre-condition: entities exist in Neo4j
  const result = await tool.execute({ entity: 'Apple Inc', depth: 2 });
  expect(result.entities.length).toBeGreaterThan(0);
  expect(result.relationships.length).toBeGreaterThan(0);
});
```

---

## Phase 6 — M14: Workflow Engine (Week 6)

**Goal:** YouTube URL ingestion works. Multi-step workflows run reliably.

### Prerequisite Reading
- `docs/prd/PRD-M14-agentic-workflows.md`
- `docs/architecture/decisions/0021-workflow-engine.md`
- `docs/architecture/sequence-diagrams/11-youtube-url-ingest.md`

### Task 6.1 — Workflow Engine unit tests

```typescript
// kms-api/src/modules/workflow/workflow-engine.spec.ts
test('sequential steps execute in order', async () => { ... });
test('parallel steps execute concurrently', async () => { ... });
test('failed step triggers retry with backoff', async () => { ... });
test('step failure after max retries marks workflow as failed', async () => { ... });
test('workflow state persists through service restart', async () => { ... });
test('concurrent workflow limit enforced (max 10 global / 3 per user)', async () => { ... });
```

### Task 6.2 — YouTube URL ingest workflow

```typescript
// kms-api/src/modules/workflow/workflows/youtube-ingest.e2e.spec.ts
test('YouTube URL workflow extracts transcript and indexes it', async () => {
  // POST /workflow/run { type: 'youtube_ingest', url: 'https://...' }
  // Assert: workflow created with status=running
  // Wait for completion (poll or SSE)
  // Assert: file appears in kms_files with source_type=youtube
  // Assert: chunks in Qdrant
  // Assert: searchable by content
});
```

---

## Phase 7 — M15: External Agents (Week 7)

**Goal:** Claude API can query the knowledge base. MCP server is functional.

### Prerequisite Reading
- `docs/prd/PRD-M15-external-agents.md`
- `docs/architecture/decisions/0023-external-agent-adapter.md`
- `docs/architecture/sequence-diagrams/14-mcp-server-claude-code.md`

### Task 7.1 — MCP Server integration test

```typescript
// kms-api/src/modules/acp/mcp/mcp-server.e2e.spec.ts
test('MCP server lists kms_search tool', async () => {
  const tools = await mcpClient.listTools();
  expect(tools.map(t => t.name)).toContain('kms_search');
  expect(tools.map(t => t.name)).toContain('kms_retrieve');
  expect(tools.map(t => t.name)).toContain('kms_graph_expand');
});

test('kms_search tool returns results', async () => {
  const result = await mcpClient.callTool('kms_search', { query: 'test', limit: 5 });
  expect(result.results.length).toBeGreaterThan(0);
});
```

---

## Phase 8 — M16: File Rendering (Week 8)

**Goal:** Files can be previewed inline without leaving the app.

### Prerequisite: Review `docs/prd/BRD-rendering-engine.md`

This phase needs a dedicated PRD. The BRD exists but a full PRD-M16 needs to be written first.

### Task 8.0 — Write PRD-M16 (before any code)

Use template at `docs/workflow/PRD-TEMPLATE.md`. Cover:
- Which renderers to build (priority order)
- Accepted MIME types per renderer
- Performance targets (≤300ms for 2MB images)
- Drawer vs page vs artifact display modes

---

## Cross-Cutting: Smart Wiki (M17–M21) — Parallel Track

These run in parallel with Phase 5–8 because wiki-compiler is already built.

### Task W.1 — Wire wiki-compiler into docker-compose properly

```bash
# Test:
docker compose -f docker-compose.kms.yml --profile wiki up -d wiki-compiler
docker compose -f docker-compose.kms.yml ps wiki-compiler
# Assert: State=running, health=healthy
```

### Task W.2 — Wiki compile end-to-end test

```python
# services/wiki-compiler/tests/test_wiki_e2e.py
def test_wiki_compile_produces_article():
  # Publish WikiCompileMessage to kms.wiki.compile
  # Wait for article to appear in wiki/ directory
  # Assert: article has valid YAML frontmatter
  # Assert: article is re-published to kms.embed
  # Assert: searchable via search-api
```

### Task W.3 — wiki-health-check produces correct report

```bash
# Test:
/wiki-health-check
# Assert: report file created at wiki/health-report-<date>.md
# Assert: report identifies known orphans and stale articles
```

---

## Appendix: Test Infrastructure Requirements

### Local test environment (docker-compose.test.yml)

Create a minimal test compose that starts only what tests need:
```yaml
services:
  postgres-test: # fresh DB, ephemeral
  rabbitmq-test:
  qdrant-test:
  neo4j-test:
```

### Test fixtures

Create `tests/fixtures/`:
- `sample.pdf` — 1-page PDF with known text
- `sample.txt` — text with specific searchable content
- `sample.py` — Python file for code extractor test
- `sample.mp3` — short audio for transcription test
- `sample-drive-response.json` — mock Google Drive API response

### CI integration (future)

Once Phase 0 is done, add GitHub Actions workflow:
```yaml
# .github/workflows/test.yml
- kms-api unit + integration tests
- search-api unit tests
- Python worker unit tests
- Pipeline integration tests (docker-compose up test stack)
```

---

## How to Resume a Session

When starting a new session:

1. `cat docs/STATUS.md` — read Current Focus and check for manual checkpoints
2. `cat docs/TDD-MASTER-PLAN.md | grep -A5 "Phase X"` where X = current phase
3. Find first unchecked `[ ]` item
4. Write the test file for that item (RED first)
5. Implement (GREEN)
6. Refactor
7. Update STATUS.md checkboxes + TDD Coverage Tracker
8. Commit: `feat(phase-X): <task description> — <N> tests written, <N> passing`
