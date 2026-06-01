# 0040 — Multi-Approach Search Stack: MMR + Cross-Encoder + Graph Expansion

- **Status**: Proposed
- **Date**: 2026-04-04
- **Deciders**: Architecture Team
- **Tags**: [search, reranking, mmr, graph, cross-encoder]

## Context and Problem Statement

The existing `search-api` pipeline (BM25 → Dense ANN → RRF) returns semantically relevant results but has three known failure modes: (1) top results are often near-duplicate chunks from the same document (redundancy), (2) RRF fusion does not account for fine-grained query-document relevance (precision), and (3) results miss documents connected by topic relationships not captured in the text (coverage). We need to decide which additional retrieval and reranking techniques to add and how to layer them.

## Decision Drivers

- Each failure mode requires a different fix — a single technique cannot address all three
- Must be additive: existing BM25+dense+RRF pipeline must continue to work when new layers are disabled
- Latency budget: FIND intent p95 < 100 ms; EXPLAIN/SYNTHESIZE intent p95 < 500 ms
- Feature-flag gated: each layer independently enable/disableable in `.kms/config.json`
- No new services required for pure in-process enhancements (MMR)

## Considered Options

For each failure mode, one option was chosen:

**Redundancy fix:**
- Option A: MMR (Maximal Marginal Relevance) — TypeScript, in-process, no dependencies
- Option B: Cluster-and-pick — group by document, return top-N per cluster

**Precision fix:**
- Option A: Cross-encoder reranker (`ms-marco-MiniLM-L-6-v2`) via Python sidecar
- Option B: ColBERT late interaction (requires storing ColBERT vectors in Qdrant)

**Coverage fix:**
- Option A: Graph-neighbor expansion via Neo4j (use already-built `graph-worker` data)
- Option B: Query expansion via LLM paraphrase (requires LLM to be enabled)

## Decision Outcome

Chosen: **MMR (Option A) + Cross-Encoder (Option A) + Graph Expansion (Option A)**.

Each chosen option addresses exactly one failure mode, layers cleanly on top of the existing pipeline, and is independently feature-flag gated. MMR is pure TypeScript (no new service), cross-encoder adds one lightweight Python sidecar (~90 MB), and graph expansion reuses the already-built Neo4j data from `graph-worker`.

The three layers form a tiered enhancement structure:
1. **Tier 2 (always active for FIND+)**: BM25 + Dense + Sparse (ADR-0039) → RRF → MMR
2. **Tier 3 (EXPLAIN+ intent, feature-flagged)**: Graph Expansion → Cross-Encoder Reranker
3. **Tier 4 (SYNTHESIZE intent, LLM required)**: LLM paraphrase expansion + contextual compression

### Consequences

**Good:**
- Each layer targets a specific failure mode — independently testable and measurable
- MMR runs in < 1 ms (no I/O, no model) — always safe to enable
- Cross-encoder is feature-flagged; Tier 3 only activates for EXPLAIN/SYNTHESIZE intent — not on every search
- Graph expansion reuses existing Neo4j data — no new ETL pipeline
- All new services (`mmr.service.ts`, `rerank.service.ts`, `graph-expansion.service.ts`) are isolated — existing services untouched

**Bad / Trade-offs:**
- Cross-encoder sidecar adds ~90 MB Docker image weight + one additional network hop per Tier 3 search
- Graph expansion requires Neo4j to be running (`features.graph.enabled = true`)
- Three new TypeScript services in `search-api` — adds code surface area
- Tuning three independent feature flags increases configuration complexity

**Neutral:**
- LLM query expansion (Tier 4) is not activated by this ADR — it requires `llm.enabled = true` and is covered by existing LLM provider abstraction (ADR-0026)

## Pros and Cons of the Options

### MMR vs Cluster-and-Pick

MMR is preferred because it runs in-process with no I/O, is a well-understood algorithm with a single tunable λ parameter, and handles the redundancy failure mode without requiring document-level metadata grouping.

### Cross-Encoder vs ColBERT

Cross-encoder (`ms-marco-MiniLM-L-6-v2`) is preferred because it is ~90 MB (vs ColBERT vectors adding gigabytes to Qdrant storage), runs on CPU in ~50 ms for 50 candidates, and does not require changes to the Qdrant collection schema.

### Graph Expansion vs LLM Paraphrase

Graph expansion is preferred as the default coverage enhancement because it requires no LLM (lower latency, no cost), uses already-indexed Neo4j data, and is deterministic. LLM paraphrase is deferred to Tier 4 where LLM is already required.
